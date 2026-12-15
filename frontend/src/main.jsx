import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter, RouterProvider } from 'react-router-dom'
import './fonts.css'
import './index.css'
import App from './App.jsx'
import LinksAdd from './pages/LinksAdd.jsx'
import UnsavedProvider from './components/UnsavedProvider.jsx'
import { applyTheme, getActiveTheme } from './lib/theme.js'

// Settings this browser kept under the name before the rename (feedvault.*,
// same origin) move to feedvlt.* once, so the sidebar, sorts and mutes stay.
try {
  for (const old of Object.keys(localStorage)) {
    if (!old.startsWith('feedvault.')) continue
    const key = 'feedvlt.' + old.slice('feedvault.'.length)
    if (localStorage.getItem(key) === null) localStorage.setItem(key, localStorage.getItem(old))
    localStorage.removeItem(old)
  }
} catch { /* storage off: nothing to move */ }

// Before the first render, so a non-default theme never flashes green.
applyTheme(getActiveTheme())

// A data router (App's <Routes> under one catch-all route) for useBlocker:
// a page or dialog with unsaved edits asks before the app leaves it
// (lib/unsaved.js: UnsavedProvider holds the one blocker for all of them).
// /links/add is the bookmarklet's small window: its form alone, no app around it.
const router = createBrowserRouter([
  { path: '/links/add', element: <LinksAdd /> },
  { path: '*', element: <UnsavedProvider><App /></UnsavedProvider> },
])

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
)
