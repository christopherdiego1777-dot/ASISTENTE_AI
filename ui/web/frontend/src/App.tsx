import { useState, useCallback, useRef } from 'react'
import { ChatArea, type ChatAreaHandle } from '@/components/chat/ChatArea'
import { useChatWebSocket } from '@/hooks/useWebSocket'
import { cn } from '@/lib/utils'
import { RefreshCw, Menu, X, Sun, Moon } from "lucide-react"
import { Button } from "@/components/ui/button"
import { ScrollArea } from "@/components/ui/scroll-area"

function App() {
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [darkMode, setDarkMode] = useState(true)
  const chatAreaRef = useRef<ChatAreaHandle | null>(null)

  const {
    messages,
    currentResponse,
    isStreaming,
    isConnected,
    sendMessage,
    connect,
    disconnect,
  } = useChatWebSocket()

  const handleSend = useCallback((message: string) => {
    sendMessage(message)
    chatAreaRef.current?.scrollToBottom?.()
  }, [sendMessage])

  const handleNewChat = useCallback(() => {
    // TODO: Implement new conversation
    console.log('New chat')
  }, [])

  const toggleDarkMode = useCallback(() => {
    setDarkMode(prev => {
      const next = !prev
      document.documentElement.classList.toggle('light', !next)
      return next
    })
  }, [])

  return (
    <div className={cn(
      "flex h-screen bg-background text-foreground transition-colors",
      darkMode ? "dark" : "light"
    )}>
      {/* Sidebar */}
      <aside className={cn(
        "fixed inset-y-0 left-0 z-40 w-64 transform bg-card border-r border-border transition-transform duration-200 ease-in-out",
        sidebarOpen ? "translate-x-0" : "-translate-x-full",
        "lg:translate-x-0 lg:static lg:z-auto"
      )}>
        <div className="flex flex-col h-full">
          {/* Header */}
          <div className="flex items-center justify-between p-4 border-b border-border">
            <h1 className="font-bold text-lg">ASISTENTE_AI</h1>
            <Button
              variant="ghost"
              size="icon"
              className="lg:hidden"
              onClick={() => setSidebarOpen(false)}
              aria-label="Cerrar menú"
            >
              <X className="h-5 w-5" />
            </Button>
          </div>

          {/* Conversation list */}
          <ScrollArea className="flex-1 overflow-y-auto p-2">
            <div className="space-y-1">
              <Button
                variant="outline"
                className="w-full justify-start gap-2 px-3 py-2 text-sm"
                onClick={handleNewChat}
              >
                <span className="h-4 w-4" />
                Nueva conversación
              </Button>
              <div className="text-xs text-muted-foreground px-3 py-2">
                Historial
              </div>
              {messages.length > 0 ? (
                messages.slice(0, 10).map((msg, idx) => (
                  msg.role === 'user' && (
                    <Button
                      key={idx}
                      variant="ghost"
                      className="w-full justify-start gap-2 px-3 py-1.5 text-xs h-auto"
                    >
                      {msg.content.slice(0, 30)}{msg.content.length > 30 ? '...' : ''}
                    </Button>
                  )
                ))
              ) : (
                <div className="text-xs text-muted-foreground px-3 py-4 text-center">
                  Sin conversaciones aún
                </div>
              )}
            </div>
          </ScrollArea>

          {/* Footer */}
          <div className="p-4 border-t border-border space-y-2">
            <Button
              variant="outline"
              className="w-full justify-start gap-2"
              onClick={toggleDarkMode}
            >
              {darkMode ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
              {darkMode ? "Modo claro" : "Modo oscuro"}
            </Button>
            <Button
              variant="outline"
              className="w-full justify-start gap-2"
              onClick={() => { connect(); disconnect(); connect(); }}
            >
              <RefreshCw className="h-4 w-4" />
              Reconectar
            </Button>
          </div>
        </div>
      </aside>

      {/* Mobile sidebar overlay */}
      {sidebarOpen && (
        <div
          className="fixed inset-0 z-30 bg-black/50 lg:hidden"
          onClick={() => setSidebarOpen(false)}
          aria-hidden="true"
        />
      )}

      {/* Main chat area */}
      <main className={cn(
        "flex-1 flex flex-col min-w-0",
        "lg:ml-0"
      )}>
        {/* Top bar */}
        <header className="sticky top-0 z-20 flex items-center gap-4 px-4 py-3 border-b border-border bg-background/80 backdrop-blur-sm">
          <Button
            variant="ghost"
            size="icon"
            className="lg:hidden"
            onClick={() => setSidebarOpen(true)}
            aria-label="Abrir menú"
          >
            <Menu className="h-5 w-5" />
          </Button>
          <div className="flex-1" />
          <div className="flex items-center gap-2">
            <span className={cn(
              "w-2 h-2 rounded-full",
              isConnected ? "bg-green-500" : "bg-red-500"
            )} />
            <span className="text-sm text-muted-foreground">
              {isConnected ? "Conectado" : "Desconectado"}
            </span>
          </div>
        </header>

        {/* Chat */}
        <ChatArea
          ref={chatAreaRef}
          messages={messages}
          currentResponse={currentResponse}
          isStreaming={isStreaming}
          isConnected={isConnected}
          onSend={handleSend}
        />
      </main>
    </div>
  )
}

export default App