import { useRef, useImperativeHandle, forwardRef } from 'react'
import { ScrollArea } from "@/components/ui/scroll-area"
import { Message, MessageStreaming } from "./Message"
import { ChatInput } from "./ChatInput"
import { cn } from "@/lib/utils"
import { Sparkles, Cpu, HardDrive, MemoryStick } from "lucide-react"

export interface ChatAreaHandle {
  scrollToBottom: () => void
}

interface ChatAreaProps {
  messages: Array<{ role: 'user' | 'assistant'; content: string }>
  currentResponse: string
  isStreaming: boolean
  isConnected: boolean
  onSend: (message: string) => void
  disabled?: boolean
}

export const ChatArea = forwardRef<ChatAreaHandle, ChatAreaProps>(
  ({ messages, currentResponse, isStreaming, isConnected, onSend, disabled }, ref) => {
    const scrollAreaRef = useRef<HTMLDivElement>(null)

    useImperativeHandle(ref, () => ({
      scrollToBottom: () => {
        scrollAreaRef.current?.scrollTo({
          top: scrollAreaRef.current.scrollHeight,
          behavior: 'smooth',
        })
      },
    }))

    return (
      <div ref={scrollAreaRef} className={cn("flex flex-col h-full", "bg-background")}>
        {/* Connection status */}
        <div className="flex items-center justify-between px-4 py-2 border-b border-border bg-card">
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            <span className={cn(
              "w-2 h-2 rounded-full",
              isConnected ? "bg-green-500" : "bg-red-500"
            )} />
            <span>{isConnected ? "Conectado" : "Desconectado"}</span>
            <span className="text-xs px-2 py-0.5 rounded bg-muted">
              {isStreaming ? "Streaming..." : "Listo"}
            </span>
          </div>
          <div className="flex items-center gap-4 text-xs text-muted-foreground">
            <span className="flex items-center gap-1"><Cpu className="h-3 w-3" /> CPU</span>
            <span className="flex items-center gap-1"><MemoryStick className="h-3 w-3" /> RAM</span>
            <span className="flex items-center gap-1"><HardDrive className="h-3 w-3" /> Disco</span>
          </div>
        </div>

        {/* Messages */}
        <ScrollArea className="flex-1 overflow-y-auto p-4">
          <div className="flex flex-col gap-4 max-w-[800px] mx-auto w-full">
            {messages.map((msg, idx) => (
              <Message
                key={idx}
                role={msg.role}
                content={msg.content}
                timestamp={new Date()}
              />
            ))}
            {currentResponse && (
              <MessageStreaming
                role="assistant"
                content={currentResponse}
              />
            )}
            {messages.length === 0 && !currentResponse && (
              <div className="flex flex-col items-center justify-center h-full text-muted-foreground py-12">
                <Sparkles className="h-16 w-16 opacity-20 mb-4" />
                <h3 className="text-lg font-medium mb-2">ASISTENTE_AI</h3>
                <p className="text-sm max-w-xs text-center">
                  Tu asistente de escritorio con memoria, streaming y plugins locales.
                  Pregunta lo que necesites.
                </p>
                <div className="mt-6 flex flex-wrap gap-2 justify-center text-xs">
                  <span className="px-2 py-1 rounded bg-muted">"cpu usage"</span>
                  <span className="px-2 py-1 rounded bg-muted">"abrir calculadora"</span>
                  <span className="px-2 py-1 rounded bg-muted">"cuánta memoria tengo"</span>
                  <span className="px-2 py-1 rounded bg-muted">"qué hora es"</span>
                </div>
              </div>
            )}
          </div>
        </ScrollArea>

        {/* Input */}
        <div className="border-t border-border bg-card/50 backdrop-blur-sm">
          <ChatInput onSend={onSend} disabled={disabled || isStreaming} />
        </div>
      </div>
    )
  }
)

ChatArea.displayName = "ChatArea"