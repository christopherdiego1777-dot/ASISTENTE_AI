import { useState, useEffect, useRef, useCallback } from 'react'

export interface WSMessage {
  type: 'chunk' | 'done' | 'error'
  content?: string
  conversation_id?: string
  error?: string
}

export interface UseWebSocketOptions {
  url: string
  onMessage?: (message: WSMessage) => void
  onError?: (error: Event) => void
  onClose?: () => void
  reconnect?: boolean
  reconnectInterval?: number
}

export function useWebSocket({
  url,
  onMessage,
  onError,
  onClose,
  reconnect = true,
  reconnectInterval = 3000,
}: UseWebSocketOptions) {
  const [isConnected, setIsConnected] = useState(false)
  const [lastMessage, setLastMessage] = useState<WSMessage | null>(null)
  const wsRef = useRef<WebSocket | null>(null)
  const reconnectTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  const connect = useCallback(() => {
    if (wsRef.current?.readyState === WebSocket.OPEN) return

    const ws = new WebSocket(url)
    wsRef.current = ws

    ws.onopen = () => {
      setIsConnected(true)
      console.log('[WS] Connected')
    }

    ws.onmessage = (event) => {
      try {
        const message: WSMessage = JSON.parse(event.data)
        setLastMessage(message)
        onMessage?.(message)
      } catch (e) {
        console.error('[WS] Parse error:', e)
      }
    }

    ws.onerror = (event) => {
      console.error('[WS] Error:', event)
      onError?.(event)
    }

    ws.onclose = () => {
      setIsConnected(false)
      console.log('[WS] Disconnected')
      onClose?.()

      if (reconnect) {
        reconnectTimeoutRef.current = setTimeout(() => {
          connect()
        }, reconnectInterval)
      }
    }
  }, [url, onMessage, onError, onClose, reconnect, reconnectInterval])

  const send = useCallback((data: object) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(data))
    }
  }, [])

  const disconnect = useCallback(() => {
    if (reconnectTimeoutRef.current) {
      clearTimeout(reconnectTimeoutRef.current)
    }
    wsRef.current?.close()
    wsRef.current = null
    setIsConnected(false)
  }, [])

  useEffect(() => {
    connect()
    return () => disconnect()
  }, [connect, disconnect])

  return {
    isConnected,
    lastMessage,
    send,
    connect,
    disconnect,
  }
}

export function useChatWebSocket(conversationId?: string) {
  const [messages, setMessages] = useState<Array<{ role: 'user' | 'assistant'; content: string }>>([])
  const [isStreaming, setIsStreaming] = useState(false)
  const [currentResponse, setCurrentResponse] = useState('')

  const wsUrl = `ws://${window.location.host}/ws/chat`

  const handleMessage = useCallback((message: WSMessage) => {
    if (message.type === 'chunk' && message.content) {
      setCurrentResponse(prev => prev + message.content)
      setIsStreaming(true)
    } else if (message.type === 'done') {
      if (currentResponse) {
        setMessages(prev => [...prev, { role: 'assistant', content: currentResponse }])
      }
      setCurrentResponse('')
      setIsStreaming(false)
    } else if (message.type === 'error') {
      console.error('[WS] Error:', message.error)
      setIsStreaming(false)
    }
  }, [currentResponse])

  const { isConnected, send, connect, disconnect } = useWebSocket({
    url: wsUrl,
    onMessage: handleMessage,
  })

  const sendMessage = useCallback((content: string) => {
    if (!content.trim()) return

    setMessages(prev => [...prev, { role: 'user', content }])
    setCurrentResponse('')

    send({
      message: content,
      conversation_id: conversationId,
    })
  }, [send, conversationId])

  return {
    messages,
    currentResponse,
    isStreaming,
    isConnected,
    sendMessage,
    connect,
    disconnect,
  }
}