"""Dynamic plugin discovery built on importlib and class introspection."""

from __future__ import annotations

import importlib.util
import inspect
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from plugins.base_plugin import BasePlugin, PluginResult

logger = logging.getLogger(__name__)


class PluginManager:
    """Load plugin modules from disk and route queries to their handlers.

    Args:
        plugin_directories: Directories scanned for Python modules. Files whose
            name starts with an underscore and the base contract module are
            skipped.
    """

    def __init__(self, plugin_directories: Sequence[Path]) -> None:
        self._plugin_directories = tuple(Path(directory) for directory in plugin_directories)
        self._plugins: dict[str, BasePlugin] = {}

    @property
    def plugins(self) -> tuple[BasePlugin, ...]:
        """Registered plugin instances ordered by priority and name."""
        return tuple(sorted(self._plugins.values(), key=lambda plugin: (plugin.priority, plugin.name)))

    def discover(self) -> int:
        """Load every plugin module and return the number of registered plugins."""
        self._plugins.clear()
        for directory in self._plugin_directories:
            if not directory.is_dir():
                logger.warning("Plugin directory does not exist: %s", directory)
                continue
            for module_path in sorted(directory.glob("*.py")):
                if module_path.stem.startswith("_") or module_path.stem == "base_plugin":
                    continue
                self._load_module(module_path)
        names = ", ".join(plugin.name for plugin in self.plugins) or "none"
        logger.info("Registered %d plugin(s): %s", len(self._plugins), names)
        return len(self._plugins)

    def register(self, plugin: BasePlugin) -> bool:
        """Register a plugin instance, rejecting duplicate names."""
        if plugin.name in self._plugins:
            logger.warning(
                "Plugin name '%s' is already registered, skipping %s",
                plugin.name,
                type(plugin).__name__,
            )
            return False
        self._plugins[plugin.name] = plugin
        logger.debug("Registered plugin '%s' from %s", plugin.name, type(plugin).__name__)
        return True

    def resolve(self, query: str) -> BasePlugin | None:
        """Return the highest-scoring plugin for the query, if any."""
        best_plugin: BasePlugin | None = None
        best_key: tuple[int, int] | None = None
        for plugin in self.plugins:
            score = plugin.match_score(query)
            if score <= 0:
                continue
            key = (score, -plugin.priority)
            if best_key is None or key > best_key:
                best_key = key
                best_plugin = plugin
        return best_plugin

    def execute(self, query: str) -> PluginResult | None:
        """Route the query to a matching plugin and return its result.

        Returns None when no registered plugin claims the query.
        """
        plugin = self.resolve(query)
        if plugin is None:
            return None
        logger.info("Routing query to plugin '%s'", plugin.name)
        try:
            result = plugin.execute(query)
        except Exception:
            logger.exception("Plugin '%s' raised an unexpected error", plugin.name)
            return PluginResult(plugin=plugin.name, success=False, message="The plugin could not complete the request.")
        if result.success:
            logger.info("Plugin '%s' handled the query", plugin.name)
        else:
            logger.warning("Plugin '%s' reported a failure: %s", plugin.name, result.message)
        return result

    def _load_module(self, module_path: Path) -> None:
        module_name = f"asistente_ai_plugin_{module_path.stem}"
        spec = importlib.util.spec_from_file_location(module_name, module_path)
        if spec is None or spec.loader is None:
            logger.error("Could not create an import spec for %s", module_path.name)
            return
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop(module_name, None)
            logger.exception("Failed to import plugin module %s", module_path.name)
            return

        loaded = 0
        for _, candidate in inspect.getmembers(module, inspect.isclass):
            if candidate is BasePlugin or not issubclass(candidate, BasePlugin):
                continue
            if candidate.__module__ != module.__name__ or inspect.isabstract(candidate):
                continue
            try:
                instance = candidate()
            except Exception:
                logger.exception("Failed to instantiate plugin class %s", candidate.__name__)
                continue
            if self.register(instance):
                loaded += 1
        if loaded == 0:
            logger.warning("No concrete plugin classes found in %s", module_path.name)
