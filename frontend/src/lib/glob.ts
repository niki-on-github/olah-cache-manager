/** Glob-ish matcher used by the file picker. Mirrors the backend's selection rules:
 * `*` matches anything (including `/`), `?` one char; a pattern matches the full
 * path or the basename. Without wildcards it is a case-insensitive substring match. */
export function matcher(pattern: string): (path: string) => boolean {
	const p = pattern.trim()
	if (!p) return () => true
	if (!/[*?[]/.test(p)) {
		const needle = p.toLowerCase()
		return (path) => path.toLowerCase().includes(needle)
	}
	const re = new RegExp(
		'^' +
			p
				.split('')
				.map((c) => (c === '*' ? '.*' : c === '?' ? '.' : c.replace(/[.+^${}()|\\\]]/g, '\\$&')))
				.join('') +
			'$',
	)
	return (path) => re.test(path) || re.test(path.slice(path.lastIndexOf('/') + 1))
}
