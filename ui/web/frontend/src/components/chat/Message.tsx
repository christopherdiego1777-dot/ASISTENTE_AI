import { cn } from "@/lib/utils"
import { formatTime } from "@/lib/utils"

interface MessageProps {
  role: 'user' | 'assistant'
  content: string
  timestamp?: Date
  isStreaming?: boolean
}

export function Message({ role, content, timestamp, isStreaming }: MessageProps) {
  return (
    <div className={cn(
      "flex gap-3 px-4 py-2 max-w-[800px] mx-auto",
      role === 'user' ? 'justify-end' : 'justify-start'
    )}>
      <div className={cn(
        "relative max-w-[70%] rounded-2xl px-4 py-2",
        role === 'user'
          ? 'bg-primary text-primary-foreground rounded-tr-none'
          : 'bg-muted text-muted-foreground rounded-tl-none'
      )}>
        <div className="whitespace-pre-wrap break-words">
          {content}
        </div>
        {isStreaming && (
          <span className="absolute bottom-1 right-2 text-xs opacity-50 animate-pulse">
            ●
          </span>
        )}
      </div>
      <time className={cn(
        "text-xs opacity-40 mt-1",
        role === 'user' ? 'text-right w-8' : 'text-left ml-8'
      )}>
        {timestamp ? formatTime(timestamp) : formatTime(new Date())}
      </time>
    </div>
  )
}

interface MessageStreamingProps {
  role: 'user' | 'assistant'
  content: string
}

export function MessageStreaming({ role, content }: MessageStreamingProps) {
  return (
    <div className={cn(
      "flex gap-3 px-4 py-2 max-w-[800px] mx-auto",
      role === 'user' ? 'justify-end' : 'justify-start'
    )}>
      <div className={cn(
        "relative max-w-[70%] rounded-2xl px-4 py-2",
        role === 'user'
          ? 'bg-primary text-primary-foreground rounded-tr-none'
          : 'bg-muted text-muted-foreground rounded-tl-none'
      )}>
        <div className="whitespace-pre-wrap break-words">
          {content}
          <span className="inline-block w-1 h-5 bg-current animate-pulse ml-1 align-bottom" />
        </div>
      </div>
    </div>
  )
}