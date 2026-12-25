// Client of the chat assistant. The events are described in
// services/chat-agent-service/app/agent.py; change both sides together.

import { authService } from './auth.service';

export interface ChatRequest {
  message: string;
  symbol: string;
  currentPrice?: number | null;
  conversationId?: string;
}

// An article the answer cites as [n].
export interface ChatSource {
  n: number;
  title: string;
  link: string;
  published_at: string;
}

export interface ChatEvent {
  text?: string;
  notice?: string;
  sources?: ChatSource[];
}

export async function* streamChat(
  request: ChatRequest,
  signal: AbortSignal,
): AsyncGenerator<ChatEvent> {
  const send = () =>
    fetch('/api/chatbot', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${sessionStorage.getItem('accessToken')}`,
      },
      body: JSON.stringify(request),
      signal,
    });

  let response = await send();
  if (response.status === 401) {
    try {
      await authService.refreshToken();
    } catch {
      authService.logout();
      throw new Error('Session expired. Please login again.');
    }
    response = await send();
  }
  if (response.status === 429) {
    const seconds = response.headers.get('Retry-After');
    yield { notice: `That was too fast. Please ask again in ${seconds} seconds.` };
    return;
  }
  if (!response.ok || !response.body) {
    throw new Error(`The assistant answered with status ${response.status}`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  while (true) {
    const { done, value } = await reader.read();
    if (done) return;

    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split('\n\n');
    buffer = frames.pop() ?? ''; // may be cut in the middle of an event

    for (const frame of frames) {
      const data = frame.replace(/^data: /, '');
      if (data === '[DONE]') return;
      yield JSON.parse(data) as ChatEvent;
    }
  }
}
