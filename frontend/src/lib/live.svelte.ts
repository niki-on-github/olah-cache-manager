import { api, type Job, type JobEvent, type JobFile } from './api'

/**
 * Live job state fed by the backend's SSE stream (`/api/events`).
 *
 * Job summaries are always tracked. Per-file details are only kept for jobs the
 * user has expanded (`watch(id)`), since a whole-repo job can have thousands of
 * files; events carry the files that changed since the last tick.
 */
class LiveState {
	jobs = $state<Record<string, Job>>({})
	files = $state<Record<string, Record<string, JobFile>>>({})
	connected = $state(false)
	cacheVersion = $state(0)
	now = $state(Date.now() / 1000)

	#source: EventSource | null = null
	#watched = new Set<string>()

	get list(): Job[] {
		return Object.values(this.jobs).sort((a, b) => b.created_at - a.created_at)
	}

	get activeCount(): number {
		return this.list.filter((j) => ['queued', 'resolving', 'running'].includes(j.status)).length
	}

	connect() {
		if (this.#source) return
		const src = new EventSource('/api/events')
		this.#source = src
		src.onopen = () => (this.connected = true)
		src.onerror = () => (this.connected = false) // EventSource reconnects by itself
		src.onmessage = (msg) => this.#apply(JSON.parse(msg.data) as JobEvent)
		setInterval(() => (this.now = Date.now() / 1000), 1000)
	}

	#apply(ev: JobEvent) {
		switch (ev.type) {
			case 'snapshot': {
				const next: Record<string, Job> = {}
				for (const j of ev.jobs) next[j.id] = j
				this.jobs = next
				for (const id of this.#watched) void this.#loadFiles(id)
				break
			}
			case 'job': {
				this.jobs[ev.job.id] = ev.job
				const map = this.files[ev.job.id]
				if (map) for (const f of ev.files) map[f.path] = f
				break
			}
			case 'removed':
				delete this.jobs[ev.id]
				delete this.files[ev.id]
				this.#watched.delete(ev.id)
				break
			case 'cache_changed':
				this.cacheVersion++
				break
		}
	}

	async #loadFiles(id: string) {
		try {
			const detail = await api.job(id)
			const map: Record<string, JobFile> = {}
			for (const f of detail.files) map[f.path] = f
			this.files[id] = map
		} catch {
			/* job removed meanwhile */
		}
	}

	watch(id: string) {
		this.#watched.add(id)
		void this.#loadFiles(id)
	}

	unwatch(id: string) {
		this.#watched.delete(id)
		delete this.files[id]
	}
}

export const live = new LiveState()
