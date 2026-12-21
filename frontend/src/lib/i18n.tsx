import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';

export type Locale = 'en' | 'ar';
export type Direction = 'ltr' | 'rtl';

interface DirectionContextValue {
  locale: Locale;
  direction: Direction;
  setLocale: (locale: Locale) => void;
}

const DirectionContext = createContext<DirectionContextValue>({
  locale: 'en',
  direction: 'ltr',
  setLocale: () => undefined,
});

const LOCALE_STORAGE_KEY = 'paylink.locale';

// eslint-disable-next-line react-refresh/only-export-components
export function directionForLocale(locale: Locale): Direction {
  return locale === 'ar' ? 'rtl' : 'ltr';
}

export function DirectionProvider({ children }: { children: ReactNode }) {
  const [locale, setLocale] = useState<Locale>(() => {
    if (typeof window === 'undefined') return 'en';
    return window.localStorage.getItem(LOCALE_STORAGE_KEY) === 'ar' ? 'ar' : 'en';
  });
  const direction = directionForLocale(locale);

  useEffect(() => {
    document.documentElement.lang = locale;
    document.documentElement.dir = direction;
    window.localStorage.setItem(LOCALE_STORAGE_KEY, locale);
  }, [locale, direction]);

  const value = useMemo(
    () => ({ locale, direction, setLocale }),
    [locale, direction],
  );

  return <DirectionContext.Provider value={value}>{children}</DirectionContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useDirection(): DirectionContextValue {
  return useContext(DirectionContext);
}
