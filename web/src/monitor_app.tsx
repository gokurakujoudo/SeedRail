import React from 'react'
import { createRoot } from 'react-dom/client'
import { ChakraProvider, defaultSystem } from '@chakra-ui/react'
import './monitor_styles.css'
import { SessionGate } from './session_gate'
import './panel_headers.css'
createRoot(document.getElementById('root')!).render(
  <ChakraProvider value={defaultSystem}>
    <SessionGate />
  </ChakraProvider>,
)
