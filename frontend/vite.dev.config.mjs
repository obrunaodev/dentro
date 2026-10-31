import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.dirname(fileURLToPath(import.meta.url));
const modules = process.env.DENTRO_DEV_NODE_MODULES;
const backend = process.env.DENTRO_DEV_BACKEND || 'http://127.0.0.1:18735';

export default {
  root,
  resolve: modules ? { alias: {
    'react-dom': path.join(modules, 'react-dom'),
    react: path.join(modules, 'react'),
  } } : undefined,
  server: {
    host: '127.0.0.1',
    port: 5179,
    strictPort: true,
    proxy: {
      '/api': { target: backend },
      '/catalog.json': { target: backend, rewrite: () => '/api/catalog' },
    },
  },
};
