import { useSyncExternalStore } from "react";

/** Whether a CSS media query matches, following changes (resize, rotation). */
export function useMediaQuery(query: string): boolean {
  return useSyncExternalStore(
    (onChange) => {
      const list = window.matchMedia(query);
      list.addEventListener("change", onChange);
      return () => list.removeEventListener("change", onChange);
    },
    () => window.matchMedia(query).matches,
    () => false,
  );
}

/** Below Tailwind's `lg` (1024px): phones and portrait tablets, where the
 * mobile drawer replaces the top menu and the search page stacks its panes. */
export const useCompact = () => useMediaQuery("(max-width: 1023.98px)");

/** Below Tailwind's `sm` (640px): phones, where grids become stacked cards. */
export const usePhone = () => useMediaQuery("(max-width: 639.98px)");
