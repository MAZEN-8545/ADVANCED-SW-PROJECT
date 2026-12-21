import { Droplets, Smartphone, Wifi, Zap, type LucideIcon } from 'lucide-react';
import type { Biller, BillerCategory } from '@/types/api';

export interface CategoryMeta {
  label: string;
  icon: LucideIcon;
  iconClass: string;
  chipClass: string;
}

export const categoryMeta: Record<BillerCategory, CategoryMeta> = {
  ELECTRICITY: {
    label: 'Electricity',
    icon: Zap,
    iconClass: 'text-amber-600',
    chipClass: 'bg-amber-50 ring-amber-200/70',
  },
  WATER: {
    label: 'Water',
    icon: Droplets,
    iconClass: 'text-sky-600',
    chipClass: 'bg-sky-50 ring-sky-200/70',
  },
  MOBILE: {
    label: 'Mobile',
    icon: Smartphone,
    iconClass: 'text-emerald-600',
    chipClass: 'bg-emerald-50 ring-emerald-200/70',
  },
  INTERNET: {
    label: 'Internet',
    icon: Wifi,
    iconClass: 'text-violet-600',
    chipClass: 'bg-violet-50 ring-violet-200/70',
  },
};

export function getCategoryMeta(category: BillerCategory): CategoryMeta {
  return (
    categoryMeta[category] ?? {
      label: category,
      icon: Zap,
      iconClass: 'text-slate-600',
      chipClass: 'bg-slate-50 ring-slate-200/70',
    }
  );
}

export function billerNameForCode(code: string, billers: Biller[] | undefined): string {
  const match = billers?.find((biller) => biller.code === code);
  return match?.name ?? code;
}

export function findServiceInCatalog(
  billers: Biller[] | undefined,
  servicePublicId: string,
): { biller: Biller; service: Biller['services'][number] } | null {
  if (!billers) return null;
  for (const biller of billers) {
    const service = biller.services.find((item) => item.public_id === servicePublicId);
    if (service) return { biller, service };
  }
  return null;
}
