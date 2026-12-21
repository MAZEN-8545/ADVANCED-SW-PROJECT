import { useState } from 'react';
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom';
import {
  BadgeCheck,
  BookOpen,
  LayoutDashboard,
  LogOut,
  Menu,
  Percent,
  ReceiptText,
  RotateCcw,
  ScrollText,
  ShieldAlert,
  Users,
} from 'lucide-react';
import { BrandMark } from '@/components/common/Brand';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from '@/components/ui/sheet';
import { useAdminAuth } from '@/features/admin/AdminAuthProvider';
import { cn } from '@/lib/cn';
import { adminPaths } from '@/routes/paths';

const adminNavItems = [
  { to: adminPaths.dashboard, label: 'Dashboard', icon: LayoutDashboard, end: true },
  { to: adminPaths.customers, label: 'Customers', icon: Users, end: false },
  { to: adminPaths.agents, label: 'Agents', icon: BadgeCheck, end: false },
  { to: adminPaths.payments, label: 'Payments', icon: ReceiptText, end: false },
  { to: adminPaths.refunds, label: 'Refunds', icon: RotateCcw, end: false },
  { to: adminPaths.catalog, label: 'Biller catalog', icon: BookOpen, end: false },
  { to: adminPaths.fees, label: 'Fees & commission', icon: Percent, end: false },
  { to: adminPaths.limits, label: 'Limits & fraud', icon: ShieldAlert, end: false },
  { to: adminPaths.audit, label: 'Audit log', icon: ScrollText, end: false },
];

const supportNavItems = [
  { to: adminPaths.supportRefunds, label: 'Refund queue', icon: RotateCcw, end: true },
];

function AdminSidebar({ onNavigate }: { onNavigate?: () => void }) {
  const { session, signOut } = useAdminAuth();
  const isSupport = session?.role === 'support';
  const navItems = isSupport ? supportNavItems : adminNavItems;
  const home = isSupport ? adminPaths.supportRefunds : adminPaths.dashboard;

  return (
    <div className="flex h-full flex-col bg-slate-950 text-slate-100">
      <div className="flex items-center px-5 py-6">
        <Link
          to={home}
          onClick={onNavigate}
          className="inline-flex items-center gap-2.5 rounded-lg"
        >
          <BrandMark />
          <span className="flex flex-col leading-tight">
            <span className="text-lg font-bold tracking-tight text-white">PayLink</span>
            <span className="text-[11px] font-medium text-indigo-300">Admin Portal</span>
          </span>
        </Link>
      </div>

      <nav className="flex-1 space-y-1 overflow-y-auto px-3" aria-label="Admin navigation">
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
                  ? 'bg-indigo-500/15 text-white shadow-sm ring-1 ring-indigo-400/25'
                  : 'text-slate-400 hover:bg-white/5 hover:text-slate-100',
              )
            }
          >
            {({ isActive }) => (
              <>
                <Icon
                  className={cn('size-5 shrink-0', isActive ? 'text-indigo-300' : 'text-slate-500')}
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
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold text-white">
              {session?.displayName || session?.username || 'Staff'}
            </p>
            <p className="truncate text-xs text-slate-400">@{session?.username}</p>
          </div>
          <div className="mt-3 flex items-center justify-between text-[11px] text-slate-400">
            <span>Access level</span>
            <Badge
              variant={session?.role === 'admin' ? 'info' : 'violet'}
              className="border-white/10 bg-white/5 text-slate-100"
            >
              {session?.role === 'admin' ? 'Administrator' : 'Support'}
            </Badge>
          </div>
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

export function AdminLayout() {
  const [mobileOpen, setMobileOpen] = useState(false);
  const location = useLocation();
  const { session } = useAdminAuth();

  return (
    <div className="min-h-screen bg-background">
      <aside className="fixed inset-y-0 start-0 z-40 hidden w-64 lg:block">
        <AdminSidebar />
      </aside>

      <div className="lg:ps-64">
        <header className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b border-border bg-card/95 px-4 backdrop-blur lg:hidden">
          <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
            <SheetTrigger asChild>
              <Button variant="ghost" size="icon-sm" aria-label="Open admin navigation menu">
                <Menu className="size-5" />
              </Button>
            </SheetTrigger>
            <SheetContent className="border-e-0 p-0">
              <SheetTitle className="sr-only">Admin navigation menu</SheetTitle>
              <AdminSidebar onNavigate={() => setMobileOpen(false)} />
            </SheetContent>
          </Sheet>
          <div className="flex items-center gap-2">
            <BrandMark className="size-8" />
            <span className="text-base font-bold tracking-tight">PayLink Admin</span>
          </div>
          {session ? (
            <Badge variant="neutral" className="ms-auto">
              {session.role === 'admin' ? 'Admin' : 'Support'}
            </Badge>
          ) : null}
        </header>

        <main className="mx-auto w-full max-w-[1600px] px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
          <div key={location.pathname} className="animate-fade-in">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
}
