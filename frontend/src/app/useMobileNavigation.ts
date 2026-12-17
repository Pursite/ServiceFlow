import { useLayoutEffect, useRef, useState } from 'react'
import type { MouseEvent } from 'react'
import { useLocation } from 'react-router'

export function useMobileNavigation<Content extends HTMLElement>() {
  const { key, pathname, search, hash } = useLocation()
  const [openFor, setOpenFor] = useState('')
  const open = openFor === key
  const toggle = useRef<HTMLButtonElement>(null)
  const content = useRef<Content>(null)
  const focusAfterNavigation = useRef(false)

  useLayoutEffect(() => {
    if (!focusAfterNavigation.current) return
    focusAfterNavigation.current = false
    content.current?.focus()
  }, [key])

  function closeMenu() {
    setOpenFor('')
    toggle.current?.focus()
  }

  function followLink(event: MouseEvent<HTMLAnchorElement>) {
    if (!open || event.defaultPrevented || event.button !== 0 ||
      event.metaKey || event.altKey || event.ctrlKey || event.shiftKey) return

    const destination = new URL(event.currentTarget.href)
    if (destination.pathname.replace(/\/+$/, '') === pathname.replace(/\/+$/, '') &&
      destination.search === search && destination.hash === hash) {
      event.preventDefault()
      closeMenu()
      return
    }
    focusAfterNavigation.current = true
    setOpenFor('')
  }

  return {
    open, toggle, content, closeMenu, followLink,
    toggleMenu: () => open ? closeMenu() : setOpenFor(key),
  }
}
