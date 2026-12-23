// Keep editor workers on the same origin without granting blob script permissions.
self.MonacoEnvironment = { baseUrl: '/assets/' }
importScripts('/assets/vs/base/worker/workerMain.js')
