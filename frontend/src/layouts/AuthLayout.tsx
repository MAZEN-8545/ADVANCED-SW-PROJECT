import type { ReactNode } from 'react';
import { CheckCircle2, ShieldCheck, Wallet } from 'lucide-react';
import { BrandLink } from '@/components/common/Brand';

const highlights = [
  {
    icon: Wallet,
    title: 'One wallet for every bill',
    description: 'Keep your balance, holds and transaction history in one clear view.',
  },
  {
    icon: CheckCircle2,
    title: 'Know the total before you pay',
    description: 'Review the bill amount and fees from the biller inquiry before confirming.',
  },
  {
    icon: ShieldCheck,
    title: 'Ledger-backed and traceable',
    description: 'Every balance change and payment status event is recorded for your records.',
  },
];

export function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <div className="min-h-screen bg-background">
      <div className="grid min-h-screen lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
        <aside className="relative hidden overflow-hidden bg-slate-950 p-10 text-white lg:flex lg:flex-col lg:justify-between">
          <div
            className="pointer-events-none absolute -end-24 -top-24 size-96 rounded-full bg-emerald-500/20 blur-3xl"
            aria-hidden="true"
          />
          <div
            className="pointer-events-none absolute -bottom-32 -start-20 size-96 rounded-full bg-teal-400/10 blur-3xl"
            aria-hidden="true"
          />
          <div className="relative">
            <BrandLink dark subtitle="Customer portal" />
          </div>
          <div className="relative max-w-lg space-y-8">
            <div className="space-y-3">
              <p className="text-xs font-semibold uppercase tracking-[0.18em] text-emerald-300">
                PayLink customer portal
              </p>
              <h1 className="text-4xl font-bold leading-tight tracking-tight">
                Pay bills clearly, from inquiry to receipt.
              </h1>
              <p className="text-base leading-relaxed text-slate-300">
                Manage your PayLink wallet, review biller quotes with fees included, and follow
                every payment status with confidence.
              </p>
            </div>
            <ul className="space-y-5">
              {highlights.map(({ icon: Icon, title, description }) => (
                <li key={title} className="flex gap-3.5">
                  <div className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-lg bg-white/10 text-emerald-300 ring-1 ring-white/10">
                    <Icon className="size-5" aria-hidden="true" />
                  </div>
                  <div>
                    <p className="text-sm font-semibold text-white">{title}</p>
                    <p className="mt-0.5 text-sm leading-relaxed text-slate-400">{description}</p>
                  </div>
                </li>
              ))}
            </ul>
          </div>
          <p className="relative text-xs text-slate-500">
            PayLink holds your wallet balance in a ledger-backed system. Never share your session
            with anyone.
          </p>
        </aside>

        <main className="flex min-h-screen flex-col">
          <div className="flex items-center justify-between px-5 py-5 lg:hidden">
            <BrandLink subtitle="Customer portal" />
          </div>
          <div className="flex flex-1 items-center justify-center px-5 pb-10 sm:px-8">
            <div className="w-full max-w-md animate-fade-in">{children}</div>
          </div>
        </main>
      </div>
    </div>
  );
}
