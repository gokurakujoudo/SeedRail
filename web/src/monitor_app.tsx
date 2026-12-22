import React from 'react'
import { createRoot } from 'react-dom/client'
import { ChakraProvider, defaultSystem } from '@chakra-ui/react'
import { SessionGate } from './session_gate'
import './monitor_styles.css'
createRoot(document.getElementById('root')!).render(
  <ChakraProvider value={defaultSystem}>
    <SessionGate />
  </ChakraProvider>,
)
