import { useEffect, useMemo, useRef, useState } from 'react';

const STORAGE_KEY = 'northstar-chat-history';
const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');
const API_URL = `${API_BASE}/api/chat`;
const HEALTH_URL = `${API_BASE}/api/health`;

const starterPrompts = [
  'Draft a production launch checklist for this chatbot app.',
  'Write a crisp FAQ for customers using this support assistant.',
  'Help me design guardrails for a public-facing AI chat product.',
];

const starterMessage = {
  id: 'welcome',
  role: 'assistant',
  content:
    'Northstar is online. Ask for product copy, workflows, support responses, rollout plans, or safe technical guidance.',
  timestamp: new Date().toISOString(),
  synthetic: true,
};

function formatTime(isoString) {
  return new Intl.DateTimeFormat(undefined, {
    hour: 'numeric',
    minute: '2-digit',
  }).format(new Date(isoString));
}

function loadStoredMessages() {
  try {
    const parsed = JSON.parse(window.localStorage.getItem(STORAGE_KEY) || '[]');
    if (!Array.isArray(parsed) || parsed.length === 0) {
      return [starterMessage];
    }
    return parsed;
  } catch {
    return [starterMessage];
  }
}

function MessageBubble({ message }) {
  const isAssistant = message.role === 'assistant';

  return (
    <article className={`message-row ${isAssistant ? 'assistant' : 'user'}`}>
      <div className="message-avatar">{isAssistant ? 'N' : 'Y'}</div>
      <div className="message-card">
        <div className="message-meta">
          <span>{isAssistant ? 'Northstar' : 'You'}</span>
          <time dateTime={message.timestamp}>{formatTime(message.timestamp)}</time>
        </div>
        <p>{message.content}</p>
      </div>
    </article>
  );
}

function StatusPill({ health }) {
  if (!health) {
    return <span className="status-pill idle">Checking backend</span>;
  }

  if (!health.configured) {
    return <span className="status-pill warning">Model not configured</span>;
  }

  return <span className="status-pill online">{health.provider} ready</span>;
}

export default function App() {
  const [messages, setMessages] = useState(() => loadStoredMessages());
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [health, setHealth] = useState(null);
  const [requestId, setRequestId] = useState('');
  const abortRef = useRef(null);
  const listRef = useRef(null);

  const stats = useMemo(() => {
    const realMessages = messages.filter((message) => !message.synthetic);
    return {
      turns: Math.floor(realMessages.length / 2),
      lastRole: realMessages.at(-1)?.role || 'assistant',
      replies: realMessages.filter((message) => message.role === 'assistant').length,
    };
  }, [messages]);

  useEffect(() => {
    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify(messages.filter((message) => !message.synthetic))
    );
  }, [messages]);

  useEffect(() => {
    listRef.current?.scrollTo({ top: listRef.current.scrollHeight, behavior: 'smooth' });
  }, [messages, loading]);

  useEffect(() => {
    const controller = new AbortController();

    async function fetchHealth() {
      try {
        const response = await fetch(HEALTH_URL, { signal: controller.signal });
        if (!response.ok) {
          throw new Error('Health check failed');
        }
        const payload = await response.json();
        setHealth(payload);
      } catch {
        setHealth({ configured: false, provider: 'offline', environment: 'unknown' });
      }
    }

    fetchHealth();
    return () => controller.abort();
  }, []);

  async function sendMessage(promptOverride) {
    const nextMessage = (promptOverride ?? input).trim();
    if (!nextMessage || loading) {
      return;
    }

    const controller = new AbortController();
    abortRef.current = controller;
    setLoading(true);
    setError('');

    const userMessage = {
      id: crypto.randomUUID(),
      role: 'user',
      content: nextMessage,
      timestamp: new Date().toISOString(),
    };

    const nextMessages = [...messages, userMessage];
    setMessages(nextMessages);
    setInput('');

    try {
      const response = await fetch(API_URL, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          message: nextMessage,
          history: messages
            .filter((message) => !message.synthetic)
            .slice(-16)
            .map(({ role, content }) => ({ role, content })),
        }),
        signal: controller.signal,
      });

      const payload = await response.json().catch(() => ({
        detail: 'The backend returned an unreadable response.',
      }));

      if (!response.ok) {
        throw new Error(payload.detail || 'Request failed');
      }

      setRequestId(payload.request_id || '');
      setMessages((currentMessages) => [
        ...currentMessages,
        {
          id: crypto.randomUUID(),
          role: 'assistant',
          content: payload.reply,
          timestamp: new Date().toISOString(),
        },
      ]);
    } catch (requestError) {
      if (requestError.name === 'AbortError') {
        setError('Request cancelled.');
      } else {
        setError(requestError.message || 'Unable to reach the chat backend.');
      }
    } finally {
      setLoading(false);
      abortRef.current = null;
    }
  }

  function handleKeyDown(event) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      sendMessage();
    }
  }

  function handleReset() {
    setMessages([starterMessage]);
    setError('');
    setRequestId('');
    window.localStorage.removeItem(STORAGE_KEY);
  }

  return (
    <div className="app-shell">
      <div className="background-orb orb-a" />
      <div className="background-orb orb-b" />
      <main className="layout">
        <section className="hero-panel">
          <div className="hero-copy">
            <span className="eyebrow">Deploy-ready AI support</span>
            <h1>Modern chat UX with a safer Python backend.</h1>
            <p>
              Northstar packages a polished React interface, validated chat API,
              request throttling, health checks, and provider-based model routing for real
              deployments.
            </p>
          </div>

          <div className="hero-grid">
            <article className="info-card accent-card">
              <span>Conversation turns</span>
              <strong>{stats.turns}</strong>
              <p>Persisted locally in the browser for a smooth return visit.</p>
            </article>
            <article className="info-card">
              <span>Assistant replies</span>
              <strong>{stats.replies}</strong>
              <p>Backend responses are validated, rate-limited, and tagged with a request id.</p>
            </article>
            <article className="info-card">
              <span>Last sender</span>
              <strong>{stats.lastRole}</strong>
              <p>Enter sends, Shift+Enter adds a new line, and cancel stops an in-flight request.</p>
            </article>
          </div>

          <div className="prompt-panel">
            <div className="prompt-panel-header">
              <h2>Fast starts</h2>
              <button type="button" className="ghost-button" onClick={handleReset}>
                Clear chat
              </button>
            </div>
            <div className="prompt-list">
              {starterPrompts.map((prompt) => (
                <button key={prompt} type="button" className="prompt-chip" onClick={() => sendMessage(prompt)}>
                  {prompt}
                </button>
              ))}
            </div>
          </div>
        </section>

        <section className="chat-panel">
          <header className="chat-header">
            <div>
              <span className="eyebrow">Northstar Chat</span>
              <h2>Customer-ready conversation workspace</h2>
            </div>
            <div className="header-badges">
              <StatusPill health={health} />
              {health?.model ? <span className="status-pill muted">{health.model}</span> : null}
            </div>
          </header>

          {!health?.configured ? (
            <div className="banner warning-banner">
              Add `OPENAI_API_KEY` or `COHERE_API_KEY` in the backend environment to enable
              live model replies.
            </div>
          ) : null}

          {error ? <div className="banner error-banner">{error}</div> : null}

          <div className="message-list" ref={listRef}>
            {messages.map((message) => (
              <MessageBubble key={message.id} message={message} />
            ))}

            {loading ? (
              <article className="message-row assistant typing-row">
                <div className="message-avatar">N</div>
                <div className="message-card typing-card">
                  <div className="message-meta">
                    <span>Northstar</span>
                    <span>Responding</span>
                  </div>
                  <div className="typing-dots">
                    <span />
                    <span />
                    <span />
                  </div>
                </div>
              </article>
            ) : null}
          </div>

          <div className="composer-panel">
            <label className="composer-label" htmlFor="chat-input">
              Message
            </label>
            <textarea
              id="chat-input"
              value={input}
              onChange={(event) => setInput(event.target.value)}
              onKeyDown={handleKeyDown}
              placeholder="Ask for rollout plans, support drafts, documentation, or product guidance..."
              rows={4}
              maxLength={4000}
            />
            <div className="composer-footer">
              <div className="composer-meta">
                <span>{input.trim().length}/4000</span>
                {requestId ? <span>Last request: {requestId.slice(0, 8)}</span> : null}
              </div>
              <div className="composer-actions">
                {loading ? (
                  <button
                    type="button"
                    className="ghost-button"
                    onClick={() => abortRef.current?.abort()}
                  >
                    Cancel
                  </button>
                ) : null}
                <button type="button" className="primary-button" onClick={() => sendMessage()}>
                  Send message
                </button>
              </div>
            </div>
          </div>
        </section>
      </main>
    </div>
  );
}
