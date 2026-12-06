import { Link } from 'react-router'

export function Brand({ to }: { to?: string }) {
  const logo = <>
    <svg aria-hidden="true" viewBox="0 0 34 34" width="30" height="30" fill="none">
      <path d="M16 29C7 29 2 20 3 10c8 1 14 7 13 19Z" fill="#617957" stroke="#345839" />
      <path d="M18 29C16 18 20 7 30 3c3 12-1 23-12 26Z" fill="#42644a" stroke="#345839" />
      <path d="M8 17c4 4 6 7 8 12m10-17c-4 6-7 11-8 17" stroke="#ccd6bf" strokeWidth=".7" />
    </svg>
    <span dir="ltr"><strong>Service</strong>Flow</span>
  </>
  return to
    ? <Link to={to} className="sf-brand" aria-label="ServiceFlow">{logo}</Link>
    : <a href="/" className="sf-brand" aria-label="ServiceFlow">{logo}</a>
}
