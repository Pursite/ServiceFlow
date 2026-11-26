import { Dumbbell, Flower2, HeartPulse, LayoutGrid, Scissors } from 'lucide-react'
import type { ReactNode } from 'react'

const categories = [
  { label: 'Massage', Icon: Flower2 },
  { label: 'Training', Icon: Dumbbell },
  { label: 'Beauty', Icon: Scissors },
  { label: 'Wellness', Icon: HeartPulse },
  { label: 'Barber', Icon: Comb },
  { label: 'More', Icon: LayoutGrid },
]

function Comb() {
  return (
    <svg aria-hidden="true" width="23" height="23" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
      <path d="m3.5 15 11-11a2 2 0 0 1 2.8 0l1.2 1.2L6.2 17.5Z" />
      <path d="m7.5 16.2 3 3m-.7-5.3 3 3m-.7-5.3 3 3m-.7-5.3 3 3m-.7-5.3 3 3" />
    </svg>
  )
}

export function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <main className="auth-page">
      <div className="auth-shell">
        <div className="marketing">
          <div className="marketing-content">
            <div className="wordmark" aria-label="ServiceFlow">
              <svg aria-hidden="true" viewBox="0 0 34 34" width="30" height="30" fill="none">
                <path d="M16 29C7 29 2 20 3 10c8 1 14 7 13 19Z" fill="#617957" stroke="#345839" />
                <path d="M18 29C16 18 20 7 30 3c3 12-1 23-12 26Z" fill="#42644a" stroke="#345839" />
                <path d="M8 17c4 4 6 7 8 12m10-17c-4 6-7 11-8 17" stroke="#ccd6bf" strokeWidth=".7" />
              </svg>
              <span><strong>Service</strong>Flow</span>
            </div>
            <div className="marketing-details">
              <p className="marketing-title">Your personal services, <span>all in one place</span></p>
              <p className="marketing-description">Book trusted professionals for massage, training, beauty, wellness, and more.</p>
              <ul className="categories" aria-label="Service categories">
                {categories.map(({ label, Icon }) => (
                  <li key={label}>
                    <span className="category-icon"><Icon aria-hidden="true" size={24} strokeWidth={1.55} /></span>
                    {label}
                  </li>
                ))}
              </ul>
            </div>
          </div>
          <div className="marketing-image" aria-hidden="true" />
        </div>
        <section className="auth-card" aria-labelledby="auth-heading">
          {children}
        </section>
      </div>
    </main>
  )
}
