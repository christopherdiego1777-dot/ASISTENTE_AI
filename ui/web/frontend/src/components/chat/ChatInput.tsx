import { useState, useRef, useCallback, KeyboardEvent } from 'react'
import { Button } from "@/components/ui/button"
import { Send, Mic, MicOff } from "lucide-react"
import { cn } from "@/lib/utils"

interface ChatInputProps {
  onSend: (message: string) => void
  disabled?: boolean
  placeholder?: string
}

export function ChatInput({ onSend, disabled, placeholder = "Pregunta algo..." }: ChatInputProps) {
  const [value, setValue] = useState('')
  const [isRecording, setIsRecording] = useState(false)
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  const handleSubmit = useCallback((e?: React.FormEvent) => {
    e?.preventDefault()
    if (!value.trim() || disabled) return
    onSend(value.trim())
    setValue('')
    textareaRef.current?.focus()
  }, [value, disabled, onSend])

  const handleKeyDown = useCallback((e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      handleSubmit()
    }
  }, [handleSubmit])

  const handleVoiceToggle = useCallback(() => {
    // TODO: Implement voice recording
    setIsRecording(!isRecording)
  }, [isRecording])

  return (
    <form onSubmit={handleSubmit} className="w-full max-w-[800px] mx-auto px-4 pb-4">
      <div className="flex items-end gap-2">
        <div className="flex-1 relative">
          <textarea
            ref={textareaRef}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={placeholder}
            disabled={disabled}
            className={cn(
              "w-full min-h-[44px] max-h-[200px] resize-none rounded-xl border border-input bg-background px-4 py-3 pr-14 text-sm placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-ring focus:border-transparent disabled:opacity-50",
              "peer"
            )}
            rows={1}
            style={{
              height: 'auto',
            }}
          />
          <div className="absolute right-3 bottom-3 flex items-center gap-1">
            <Button
              type="button"
              variant="ghost"
              size="icon"
              onClick={handleVoiceToggle}
              className={cn(
                "h-8 w-8 transition-colors",
                isRecording && "text-red-500 animate-pulse"
              )}
              aria-label={isRecording ? "Detener grabación" : "Iniciar grabación"}
            >
              {isRecording ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
            </Button>
            <Button
              type="submit"
              disabled={!value.trim() || disabled}
              className="h-8 w-8 transition-colors"
              aria-label="Enviar mensaje"
            >
              <Send className="h-4 w-4" />
            </Button>
          </div>
        </div>
      </div>
    </form>
  )
}