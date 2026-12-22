import { build } from 'vite'

await build({
  configFile: false,
  build: {
    rollupOptions: {
      onwarn(warning, reportWarning) {
        // This package runs entirely in the browser. Client boundaries apply to server rendering.
        if (warning.code === 'MODULE_LEVEL_DIRECTIVE' && warning.message.includes('"use client"')) return
        reportWarning(warning)
      },
      output: {
        manualChunks: {
          react_runtime: ['react', 'react-dom/client'],
        },
      },
    },
  },
})
