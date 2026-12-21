import { useState } from 'react';
import { NavLink, Outlet, useLocation } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  AlertTriangle,
  CreditCard,
  LayoutDashboard,
  LogOut,
  Menu,
  ReceiptText,
  Wallet,
} from 'lucide-react';
import { BrandLink, BrandMark } from '@/components/common/Brand';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from '@/components/ui/sheet';
import { Skeleton } from '@/components/ui/skeleton';
import { useAuth } from '@/features/auth/AuthProvider';
import { cn } from '@/lib/cn';
import { formatDateTime, initials } from '@/lib/format';
import { queryKeys } from '@/lib/queryKeys';
import { accountsService } from '@/services/accounts';
import { paths } from '@/routes/paths';

const navItems = [
  { to: paths.dashboard, label: 'Overview', icon: LayoutDashboard, end: true },
  { to: paths.payBills, label: 'Pay bills', icon: CreditCard, end: false },
  { to: paths.wallet, label: 'Wallet', icon: Wallet, end: false },
  { to: paths.payments, label: 'Payment history', icon: ReceiptText, end: false },
];

function SidebarContent({ onNavigate }: { onNavigate?: () => void }) {
  const { signOut } = useAuth();
  const { data: account, isPending } = useQuery({
    queryKey: queryKeys.account,
    queryFn: accountsService.getMe,
  });

  return (
    <div className="flex h-full flex-col bg-slate-950 text-slate-100">
      <div className="flex items-center px-5 py-6">
        <BrandLink dark subtitle="Customer portal" onClick={onNavigate} />
      </div>

      <nav className="flex-1 space-y-1 px-3" aria-label="Main navigation">
        {navItems.map(({ to, label, icon: Icon, end }) => (
          <NavLink
            key={to}
            to={to}
            end={end}
            onClick={onNavigate}
            className={({ isActive }) =>
              cn(
                'flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition-colors',
                isActive
                  ? 'bg-white/10 text-white shadow-sm ring-1 ring-white/10'
                  : 'text-slate-400 hover:bg-white/5 hover:text-slate-100',
              )
            }
          >
            {({ isActive }) => (
              <>
                <Icon
                  className={cn('size-5 shrink-0', isActive ? 'text-emerald-300' : 'text-slate-500')}
                  aria-hidden="true"
                />
                {label}
              </>
            )}
          </NavLink>
        ))}
      </nav>

      <div className="p-3">
        <div className="rounded-xl bg-white/5 p-3.5 ring-1 ring-white/10">
          {isPending ? (
            <div className="space-y-2" aria-hidden="true">
              <Skeleton className="h-9 w-full bg-white/10" />
              <Skeleton className="h-3 w-2/3 bg-white/10" />
            </div>
          ) : account ? (
            <div className="flex items-center gap-3">
              <div className="flex size-9 shrink-0 items-center justify-center rounded-full bg-emerald-500/20 text-xs font-bold text-emerald-300 ring-1 ring-emerald-400/30">
                {initials(account.display_name)}
              </div>
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold text-white">{account.display_name}</p>
                <p className="truncate text-xs text-slate-400">{account.phone_number ?? account.id}</p>
              </div>
            </div>
          ) : (
            <p className="text-xs text-slate-400">Signed in</p>
          )}
          {account?.verification_level ? (
            <div className="mt-3 flex items-center justify-between text-[11px] text-slate-400">
              <span>Verification</span>
              <Badge
                variant={account.verification_level === 'VERIFIED' ? 'success' : 'neutral'}
                className="border-white/10 bg-white/5 text-slate-200"
              >
                {account.verification_level === 'VERIFIED' ? 'Verified' : 'Basic'}
              </Badge>
            </div>
          ) : null}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="mt-3 w-full justify-start text-slate-300 hover:bg-white/10 hover:text-white"
            onClick={() => signOut()}
          >
            <LogOut aria-hidden="true" />
            Sign out
          </Button>
        </div>
      </div>
    </div>
  );
}

export function AppLayout() {
  const [mobileOpen, setMobileOpen] = useState(false);
  const location = useLocation();
  const { data: account } = useQuery({
    queryKey: queryKeys.account,
    queryFn: accountsService.getMe,
  });

  return (
    <div className="min-h-screen bg-background">
      <aside className="fixed inset-y-0 start-0 z-40 hidden w-64 lg:block">
        <SidebarContent />
      </aside>

      <div className="lg:ps-64">
        <header className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b border-border bg-card/95 px-4 backdrop-blur supports-[backdrop-filter]:bg-card/80 lg:hidden">
          <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
            <SheetTrigger asChild>
              <Button variant="ghost" size="icon-sm" aria-label="Open navigation menu">
                <Menu className="size-5" />
              </Button>
            </SheetTrigger>
            <SheetContent className="border-e-0 p-0">
              <SheetTitle className="sr-only">Navigation menu</SheetTitle>
              <SidebarContent onNavigate={() => setMobileOpen(false)} />
            </SheetContent>
          </Sheet>
          <div className="flex items-center gap-2" onClick={() => setMobileOpen(false)}>
            <BrandMark className="size-8" />
            <span className="text-base font-bold tracking-tight">PayLink</span>
          </div>
        </header>

        <main className="mx-auto w-full max-w-7xl px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
          {account?.status === 'BLOCKED' ? (
            <Alert variant="warning" className="mb-6">
              <AlertTriangle />
              <AlertTitle>Your account is currently blocked</AlertTitle>
              <AlertDescription>
                <p>
                  {account.block_reason
                    ? `Reason: ${account.block_reason}.`
                    : 'New top-ups and payments are unavailable.'}{' '}
                  You can still view your balance and history.
                  {account.blocked_until
                    ? ` Temporary block until ${formatDateTime(account.blocked_until)}.`
                    : ''}
                </p>
              </AlertDescription>
            </Alert>
          ) : null}
          <div key={location.pathname} className="animate-fade-in">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
}
