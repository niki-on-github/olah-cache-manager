const UNITS = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']

export function bytes(n: number | null | undefined, digits = 1): string {
	if (n == null) return '?'
	let v = n
	let i = 0
	while (v >= 1024 && i < UNITS.length - 1) {
		v /= 1024
		i++
	}
	return `${i === 0 ? v : v.toFixed(digits)} ${UNITS[i]}`
}

export function rate(n: number): string {
	return n > 0 ? `${bytes(n)}/s` : '—'
}

export function duration(sec: number | null | undefined): string {
	if (sec == null || !isFinite(sec)) return '—'
	const s = Math.max(0, Math.round(sec))
	if (s < 60) return `${s}s`
	const m = Math.floor(s / 60)
	if (m < 60) return `${m}m ${s % 60}s`
	const h = Math.floor(m / 60)
	if (h < 48) return `${h}h ${m % 60}m`
	return `${Math.floor(h / 24)}d ${h % 24}h`
}

export function ago(ts: number | null | undefined, now = Date.now() / 1000): string {
	if (!ts) return '—'
	const d = now - ts
	if (d < 45) return 'just now'
	return `${duration(d)} ago`
}

export function datetime(ts: number | null | undefined): string {
	if (!ts) return '—'
	return new Date(ts * 1000).toLocaleString(undefined, {
		year: 'numeric',
		month: '2-digit',
		day: '2-digit',
		hour: '2-digit',
		minute: '2-digit',
	})
}

export function pct(done: number, total: number): number {
	return total > 0 ? Math.min(100, (done / total) * 100) : 0
}
