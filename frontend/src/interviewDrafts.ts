const volatileDrafts = new Map<string, string>()

export function readDraft(key: string) {
  const volatile = volatileDrafts.get(key)
  if (volatile !== undefined) return volatile
  try {
    return sessionStorage.getItem(key) ?? ''
  } catch {
    return ''
  }
}

export function writeDraft(key: string, value: string) {
  try {
    if (value) sessionStorage.setItem(key, value)
    else sessionStorage.removeItem(key)
    volatileDrafts.delete(key)
  } catch {
    volatileDrafts.set(key, value)
  }
}
