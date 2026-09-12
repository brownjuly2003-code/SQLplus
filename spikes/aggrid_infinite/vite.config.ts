import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

const backendPort = process.env.SQLPLUS_AGGRID_BACKEND_PORT ?? '8765';

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': {
        target: `http://127.0.0.1:${backendPort}`,
      },
    },
  },
});
