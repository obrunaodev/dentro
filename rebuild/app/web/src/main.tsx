import React, { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';

type Connection = 'checking' | 'ready' | 'unavailable';

function App() {
  const [connection, setConnection] = useState<Connection>('checking');

  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 5000);

    fetch('/api/health', { signal: controller.signal, cache: 'no-store' })
      .then(async response => {
        const body: unknown = await response.json();
        const ready = response.ok && typeof body === 'object' && body !== null
          && 'status' in body && body.status === 'ready'
          && 'database' in body && body.database === 'postgresql';
        setConnection(ready ? 'ready' : 'unavailable');
      })
      .catch(() => setConnection('unavailable'))
      .finally(() => clearTimeout(timer));

    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, []);

  const status = {
    checking: 'Verificando conexão',
    ready: 'Conexão verificada',
    unavailable: 'Conexão indisponível',
  }[connection];

  return (
    <main>
      <header>
        <a href="/" aria-label="Dentro, início">
          dentro<span>↗</span>
        </a>
        <span>ESTRUTURA INICIAL · B1.2</span>
      </header>
      <section className="intro">
        <p className="eyebrow">CONCURSOS PÚBLICOS</p>
        <h1>Catálogo de<br />concursos.</h1>
        <p className="description">
          A estrutura inicial está no ar. O catálogo e a área pessoal ainda não
          estão disponíveis nesta versão.
        </p>
      </section>
      <section className="connection" aria-labelledby="connection-title">
        <div>
          <p className="eyebrow">ESTADO DA APLICAÇÃO</p>
          <h2 id="connection-title">Conexão com a aplicação</h2>
        </div>
        <div role="status" aria-live="polite">
          <span className={`dot ${connection}`} />
          {status}
          <p>API e PostgreSQL · ambiente de verificação</p>
        </div>
      </section>
      <footer>Ambiente local de verificação</footer>
    </main>
  );
}

createRoot(document.getElementById('root')!).render(<App />);
