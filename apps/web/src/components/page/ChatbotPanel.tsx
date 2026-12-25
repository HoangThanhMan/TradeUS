// src/components/page/ChatbotPanel.tsx
'use client';

import React, { useState, useRef, useEffect } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Plus_Jakarta_Sans } from 'next/font/google';
import {
  IconRobot,
  IconSend,
  IconMessagePlus,
  IconUser,
  IconSparkles,
  IconLoader,
  IconCoin,
  IconBulb,
} from '@tabler/icons-react';

import {
  addEvent,
  streamChat,
  type ChatAnswer,
  type ChatEvent,
} from '@/src/services/chatStream';

const pjs = Plus_Jakarta_Sans({
  subsets: ['latin'],
  weight: ['500', '600', '700'],
});

interface Message extends ChatAnswer {
  id: string;
  role: 'user' | 'assistant';
  timestamp: Date;
}

interface ChatbotPanelProps {
  symbol: string;
  currentPrice?: number | null;
  onClose: () => void;
}

// The assistant refuses longer questions.
const MAX_QUESTION_LENGTH = 4000;

// Only questions the assistant has data for.
const SUGGESTED_PROMPTS = [
  'How has {symbol} moved in the last 24 hours?',
  'What is the latest news about {symbol}?',
  'What is the news sentiment for {symbol}?',
];

let lastId = 0;
const createMessage = (role: Message['role'], content: string): Message => ({
  id: String(++lastId),
  role,
  content,
  timestamp: new Date(),
});

// randomUUID only exists on https and localhost. Without an id the assistant
// answers every question on its own.
const createConversationId = () => crypto.randomUUID?.();

export function ChatbotPanel({
  symbol,
  currentPrice,
  onClose,
}: ChatbotPanelProps) {
  const [messages, setMessages] = useState<Message[]>(() => [
    createMessage(
      'assistant',
      `👋 Hello! Ask me about the price, the news or the news sentiment of ${symbol}.`,
    ),
  ]);
  const [input, setInput] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const conversationId = useRef<string | undefined>(undefined);
  const request = useRef<AbortController | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  // Not scrollIntoView: it also scrolls the page behind the panel.
  useEffect(() => {
    const list = listRef.current;
    if (list) list.scrollTop = list.scrollHeight;
  }, [messages]);

  useEffect(() => {
    inputRef.current?.focus();
    return () => request.current?.abort();
  }, []);

  const handleSend = async () => {
    const question = input.trim();
    if (!question || isLoading) return;

    const answer = createMessage('assistant', '');
    const add = (event: ChatEvent) =>
      setMessages((prev) =>
        prev.map((m) => (m.id === answer.id ? addEvent(m, event) : m)),
      );

    setMessages((prev) => [...prev, createMessage('user', question), answer]);
    setInput('');
    setIsLoading(true);

    const controller = new AbortController();
    request.current = controller;
    conversationId.current ??= createConversationId();

    try {
      const events = streamChat(
        {
          message: question,
          symbol,
          currentPrice,
          conversationId: conversationId.current,
        },
        controller.signal,
      );
      for await (const event of events) add(event);
    } catch (error) {
      if (controller.signal.aborted) return;
      console.error('Chatbot error:', error);
      add({ notice: 'The assistant is not available. Please try again in a moment.' });
    } finally {
      if (request.current === controller) setIsLoading(false);
    }
  };

  const handleKeyPress = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  const handleSuggestedPrompt = (prompt: string) => {
    const filledPrompt = prompt.replace('{symbol}', symbol);
    setInput(filledPrompt);
    inputRef.current?.focus();
  };

  const startNewChat = () => {
    request.current?.abort();
    request.current = null;
    conversationId.current = undefined;
    setIsLoading(false);
    setMessages([
      createMessage('assistant', `New chat. What would you like to know about ${symbol}?`),
    ]);
  };

  const formatTime = (date: Date) => {
    return date.toLocaleTimeString('en-US', {
      hour: '2-digit',
      minute: '2-digit',
    });
  };

  return (
    <div
      className={`w-80 bg-white border-l border-gray-200 flex flex-col h-full ${pjs.className}`}
    >
      {/* Header */}
      <div className="px-4 py-3 border-b border-gray-200 flex items-center justify-between flex-shrink-0">
        <div className="flex items-center gap-2">
          <IconRobot size={18} stroke={1.8} className="text-black" />
          <h3 className="font-semibold text-[14px] text-gray-900">
            AI Assistant
          </h3>
          <IconSparkles size={14} className="text-black" />
        </div>

        <div className="flex items-center gap-2">
          <button
            onClick={startNewChat}
            className="text-gray-400 hover:text-gray-600 transition-colors"
            title="New chat"
            aria-label="New chat"
          >
            <IconMessagePlus size={16} stroke={1.8} />
          </button>
          <button
            onClick={onClose}
            className="text-gray-400 hover:text-gray-600 transition-colors"
          >
            <svg
              className="w-5 h-5"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={2}
                d="M9 5l7 7-7 7"
              />
            </svg>
          </button>
        </div>
      </div>

      {/* Context Info */}
      <div className="px-4 py-2 bg-gray-100 border-b border-purple-100 flex-shrink-0">
        <div className="flex items-center justify-between text-xs">
          <div className="flex items-center gap-2">
            <IconCoin size={16} className="text-yellow-600" />
            <span className="font-semibold text-yellow-600">{symbol}</span>
          </div>
          {currentPrice && (
            <span className="text-yellow-600 font-medium">
              ${currentPrice.toFixed(2)}
            </span>
          )}
        </div>
      </div>

      {/* Messages */}
      <div ref={listRef} className="flex-1 overflow-y-auto p-4 space-y-4">
        {messages.map((message) => (
          <div
            key={message.id}
            className={`flex gap-2 ${
              message.role === 'user' ? 'justify-end' : 'justify-start'
            }`}
          >
            {message.role === 'assistant' && (
              <div className="w-7 h-7 rounded-full bg-gray-100 flex items-center justify-center flex-shrink-0">
                <IconRobot size={16} className="text-black" />
              </div>
            )}

            <div
              className={`max-w-[75%] rounded-lg px-3 py-2 ${
                message.role === 'user'
                  ? 'bg-purple-500 text-white'
                  : 'bg-gray-100 text-gray-900'
              }`}
            >
              {!message.content && !message.notice ? (
                <div className="flex items-center gap-2">
                  <span className="text-xs text-gray-500">
                    Thinking
                    <span className="inline-flex gap-0.5 ml-1">
                      <span
                        className="w-1 h-1 bg-gray-400 rounded-full animate-bounce"
                        style={{ animationDelay: '0ms' }}
                      />
                      <span
                        className="w-1 h-1 bg-gray-400 rounded-full animate-bounce"
                        style={{ animationDelay: '150ms' }}
                      />
                      <span
                        className="w-1 h-1 bg-gray-400 rounded-full animate-bounce"
                        style={{ animationDelay: '300ms' }}
                      />
                    </span>
                  </span>
                </div>
              ) : (
                <>
                  <div className="prose prose-sm text-[12px] max-w-none">
                    {/* The model writes no links; one it was talked into by an
                        article must not load an image or lead anywhere. */}
                    <ReactMarkdown
                      remarkPlugins={[remarkGfm]}
                      disallowedElements={['a', 'img']}
                      unwrapDisallowed
                    >
                      {message.content}
                    </ReactMarkdown>
                  </div>

                  {message.sources && (
                    <ul
                      aria-label="Sources"
                      className="mt-2 pt-2 border-t border-gray-300 space-y-1 text-[11px] text-gray-600"
                    >
                      {message.sources.map((source) => (
                        <li key={source.n}>
                          [{source.n}]{' '}
                          <a
                            href={source.link}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="underline hover:text-gray-900"
                          >
                            {source.title}
                          </a>{' '}
                          {source.published_at.slice(0, 10)}
                        </li>
                      ))}
                    </ul>
                  )}

                  {message.notice && (
                    <p className="text-[11px] mt-1 italic text-gray-600">
                      {message.notice}
                    </p>
                  )}

                  <span
                    className={`text-[10px] mt-1 block ${
                      message.role === 'user'
                        ? 'text-purple-200'
                        : 'text-gray-500'
                    }`}
                  >
                    {formatTime(message.timestamp)}
                  </span>
                </>
              )}
            </div>

            {message.role === 'user' && (
              <div className="w-7 h-7 rounded-full bg-purple-500 flex items-center justify-center flex-shrink-0">
                <IconUser size={16} className="text-white" />
              </div>
            )}
          </div>
        ))}
      </div>

      {/* Suggested Prompts */}
      {messages.length === 1 && (
        <div className="px-4 pb-2 flex-shrink-0">
          <p className="text-xs text-gray-500 mb-2 font-medium flex items-center gap-1.5">
            <IconBulb size={16} stroke={1.8} className="text-yellow-500" />
            Suggested questions:
          </p>
          <div className="space-y-1">
            {SUGGESTED_PROMPTS.map((prompt, idx) => (
              <button
                key={idx}
                onClick={() => handleSuggestedPrompt(prompt)}
                className="w-full text-left px-2 py-1.5 text-[11px] text-gray-600 bg-gray-50 hover:bg-purple-50 hover:text-purple-700 rounded border border-gray-200 hover:border-purple-200 transition-all"
              >
                {prompt.replace('{symbol}', symbol)}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Input */}
      <div className="p-3 border-t border-gray-200 flex-shrink-0">
        <div className="flex gap-2">
          <input
            ref={inputRef}
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyPress={handleKeyPress}
            placeholder="Ask me anything..."
            maxLength={MAX_QUESTION_LENGTH}
            disabled={isLoading}
            className="flex-1 px-3 py-2 text-[11px] text-black placeholder-gray-600 placeholder:text-[11px] border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-gray-300 focus:border-transparent disabled:bg-gray-100 disabled:cursor-not-allowed"
          />
          <button
            onClick={handleSend}
            disabled={!input.trim() || isLoading}
            className="px-3 py-2 bg-black text-white rounded-lg hover:bg-gray-700 transition-colors disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center"
          >
            {isLoading ? (
              <IconLoader size={18} className="animate-spin" />
            ) : (
              <IconSend size={18} stroke={1.8} />
            )}
          </button>
        </div>
        <p className="text-[10px] text-gray-400 mt-1.5 text-center">
          ⚡ Powered by Gemini AI • Not financial advice
        </p>
      </div>
    </div>
  );
}
