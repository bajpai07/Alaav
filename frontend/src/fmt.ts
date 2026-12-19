export function mmss(s: number) {
  const t = Math.max(0, Math.ceil(s))
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}`
}

/** shelter name without the SYNTHETIC prefix (the synthetic label stays visible via SyntheticTag, banner and footer). */
export const shortName = (n: string) => n.replace('SYNTHETIC ', '')
