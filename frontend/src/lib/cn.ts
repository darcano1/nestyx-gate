/** Joins class names. Components put `className` last; pass layout classes only, not overrides. */
export const cn = (...parts: (string | false | null | undefined)[]) => parts.filter(Boolean).join(' ')
