import type { ReactNode } from 'react'

export function PageIntro({ title, description, actions }: { title: ReactNode; description?: ReactNode; actions?: ReactNode }) {
  return <header className="sf-page-intro">
    <div><h1>{title}</h1>{description && <p>{description}</p>}</div>
    {actions && <div className="sf-page-actions">{actions}</div>}
  </header>
}
