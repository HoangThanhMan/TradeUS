// Proxy to chat-agent-service, which is not reachable from the browser. The
// event stream passes through unchanged.

import { NextRequest, NextResponse } from 'next/server';

const CHAT_AGENT_URL =
  process.env.CHAT_AGENT_SERVICE_URL ?? 'http://localhost:8006';

// Longer than the agent's own limit, so its fallback answer still gets through.
const REQUEST_TIMEOUT_MS = Number(process.env.CHAT_AGENT_TIMEOUT_MS ?? 60_000);

export async function POST(request: NextRequest) {
  try {
    const upstream = await fetch(`${CHAT_AGENT_URL}/chat`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        // The agent checks the token itself.
        Authorization: request.headers.get('Authorization') ?? '',
      },
      body: await request.text(),
      // A closed tab must stop the agent, or it keeps spending model quota.
      signal: AbortSignal.any([
        request.signal,
        AbortSignal.timeout(REQUEST_TIMEOUT_MS),
      ]),
    });

    const headers = new Headers({
      'Content-Type':
        upstream.headers.get('Content-Type') ?? 'application/json',
      'Cache-Control': 'no-cache',
      // Stops nginx from holding the stream back.
      'X-Accel-Buffering': 'no',
    });
    const retryAfter = upstream.headers.get('Retry-After');
    if (retryAfter) headers.set('Retry-After', retryAfter);

    return new NextResponse(upstream.body, { status: upstream.status, headers });
  } catch (error: unknown) {
    const timedOut = error instanceof Error && error.name === 'TimeoutError';
    if (!request.signal.aborted) {
      console.error('chat-agent-service is not answering:', error);
    }
    return NextResponse.json(
      { error: 'The assistant is not available' },
      { status: timedOut ? 504 : 502 },
    );
  }
}
