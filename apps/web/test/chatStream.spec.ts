import { authService } from '../src/services/auth.service';
import {
  addEvent,
  streamChat,
  type ChatAnswer,
  type ChatEvent,
} from '../src/services/chatStream';

const REQUEST = { message: 'Giá Bitcoin?', symbol: 'BTCUSDT' };

// A response whose body arrives in pieces of `size` bytes.
function stream(body: string, size: number): Response {
  const bytes = new TextEncoder().encode(body);
  return new Response(
    new ReadableStream({
      start(controller) {
        for (let i = 0; i < bytes.length; i += size) {
          controller.enqueue(bytes.slice(i, i + size));
        }
        controller.close();
      },
    }),
  );
}

async function ask(...responses: Response[]): Promise<ChatEvent[]> {
  const fetchMock = jest.fn();
  responses.forEach((response) => fetchMock.mockResolvedValueOnce(response));
  global.fetch = fetchMock;
  const events: ChatEvent[] = [];
  for await (const event of streamChat(REQUEST, new AbortController().signal)) {
    events.push(event);
  }
  expect(fetchMock).toHaveBeenCalledTimes(responses.length);
  return events;
}

beforeEach(() => {
  global.sessionStorage = { getItem: () => 'token' } as unknown as Storage;
});

describe('streamChat', () => {
  const body =
    'data: {"text": "Giá là ₿ 1\\n\\n"}\n\ndata: {"notice": "Hỏi lại"}\n\n' +
    'data: [DONE]\n\ndata: {"text": "never"}\n\n';

  it.each([1, 2, 7, 1000])('reads events that arrive in pieces of %d bytes', async (size) => {
    expect(await ask(stream(body, size))).toEqual([
      { text: 'Giá là ₿ 1\n\n' },
      { notice: 'Hỏi lại' },
    ]);
  });

  it('renews an expired login once', async () => {
    const refresh = jest.spyOn(authService, 'refreshToken').mockResolvedValue({} as never);

    const events = await ask(new Response(null, { status: 401 }), stream(body, 1000));

    expect(refresh).toHaveBeenCalledTimes(1);
    expect(events).toHaveLength(2);
  });

  it('says how long to wait after too many questions', async () => {
    const response = new Response(null, { status: 429, headers: { 'Retry-After': '42' } });

    expect(await ask(response)).toEqual([
      { notice: 'That was too fast. Please ask again in 42 seconds.' },
    ]);
  });
});

describe('addEvent', () => {
  const answer: ChatAnswer & { id: string } = { id: '1', content: 'Up' };

  it('appends text and keeps the rest', () => {
    expect(addEvent(answer, { text: ' 4%' })).toEqual({ id: '1', content: 'Up 4%' });
  });

  it('keeps an earlier notice when another one comes', () => {
    const doubtful = addEvent(answer, { notice: 'Please check: 4%.' });

    expect(addEvent(doubtful, { notice: 'I cannot remember this.' }).notice).toBe(
      'Please check: 4%. I cannot remember this.',
    );
  });
});
