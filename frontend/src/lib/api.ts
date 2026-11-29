export type RepoType = 'models' | 'datasets' | 'spaces'

export interface Disk {
	total: number
	used: number
	free: number
}

export interface Info {
	repos_path: string
	olah_url: string
	delete_enabled: boolean
	hf_token: boolean
	cache_size_limit: number | null
	download: {
		concurrency: number
		file_concurrency: number
		max_retries: number
		backoff_max: number
		stall_timeout: number
	}
	disk: Disk | null
}

export interface CachedRevision {
	sha: string
	size: number
	mtime: number
	entries: number
	files: number
	/** commit date (``lastModified`` from olah's cached revision metadata), epoch seconds */
	date: number | null
	/** cached branch/tag names currently pointing at this SHA */
	refs: string[]
}

export interface CachedRepo {
	type: RepoType
	org: string
	repo: string
	size: number
	mtime: number
	entries: number
	files: number
	revisions: CachedRevision[]
	refs: Record<string, string>
}

export interface ReposResponse {
	repos: CachedRepo[]
	total: number
	disk: Disk | null
	cache_size_limit: number | null
}

export interface RepoRef {
	rtype: RepoType
	org: string
	repo: string
	revision: string | null
	path: string | null
}

export interface RepoFile {
	path: string
	size: number | null
}

export interface FilesResponse {
	sha: string
	files: RepoFile[]
	total: number
	unknown_sizes: number
}

export type JobStatus =
	| 'queued'
	| 'resolving'
	| 'running'
	| 'paused'
	| 'done'
	| 'partial'
	| 'failed'
	| 'cancelled'

export type FileStatus = 'pending' | 'downloading' | 'retrying' | 'done' | 'failed'

export interface JobFile {
	path: string
	size: number | null
	done: number
	status: FileStatus
	attempts: number
	error: string | null
	next_retry_at: number | null
	speed: number
}

export interface Job {
	id: string
	rtype: RepoType
	org: string
	repo: string
	revision: string
	sha: string | null
	selection: { files: string[] | null; include: string[]; exclude: string[] }
	status: JobStatus
	error: string | null
	created_at: number
	updated_at: number
	started_at: number | null
	finished_at: number | null
	counts: Record<'total' | 'done' | 'failed' | 'downloading' | 'retrying' | 'pending', number>
	total_bytes: number
	done_bytes: number
	unknown_sizes: number
	speed: number
	eta: number | null
}

export interface DownloadRequest {
	rtype: RepoType
	org: string
	repo: string
	revision: string
	files: string[] | null
	include: string[]
	exclude: string[]
}

export type JobEvent =
	| { type: 'snapshot'; jobs: Job[] }
	| { type: 'job'; job: Job; files: JobFile[] }
	| { type: 'removed'; id: string }
	| { type: 'cache_changed' }

export class ApiError extends Error {
	constructor(
		message: string,
		public status: number,
	) {
		super(message)
	}
}

async function request<T>(method: string, url: string, body?: unknown): Promise<T> {
	const res = await fetch(url, {
		method,
		headers: body === undefined ? undefined : { 'content-type': 'application/json' },
		body: body === undefined ? undefined : JSON.stringify(body),
	})
	const text = await res.text()
	const data = text ? JSON.parse(text) : null
	if (!res.ok) {
		const detail = data?.detail
		const msg = typeof detail === 'string' ? detail : Array.isArray(detail) ? detail[0]?.msg : res.statusText
		throw new ApiError(msg || `HTTP ${res.status}`, res.status)
	}
	return data as T
}

const q = (params: Record<string, string>) => new URLSearchParams(params).toString()

export const api = {
	info: () => request<Info>('GET', '/api/info'),
	repos: () => request<ReposResponse>('GET', '/api/repos'),
	deleteRepo: (rtype: RepoType, org: string, repo: string, revisions: string[] | null = null) =>
		request<{ ok: boolean; freed: number; skipped_busy: number }>('POST', '/api/delete', {
			rtype,
			org,
			repo,
			revisions,
		}),
	parse: (ref: string) => request<RepoRef>('POST', '/api/parse', { ref }),
	files: (rtype: RepoType, org: string, repo: string, revision: string) =>
		request<FilesResponse>('GET', `/api/files?${q({ rtype, org, repo, revision })}`),
	jobs: () => request<{ jobs: Job[] }>('GET', '/api/downloads'),
	job: (id: string) => request<Job & { files: JobFile[] }>('GET', `/api/downloads/${id}`),
	createJob: (body: DownloadRequest) => request<Job>('POST', '/api/downloads', body),
	control: (id: string, action: 'pause' | 'resume' | 'cancel' | 'retry') =>
		request<Job>('POST', `/api/downloads/${id}/${action}`),
	removeJob: (id: string) => request<{ ok: boolean }>('DELETE', `/api/downloads/${id}`),
	clearFinished: () => request<{ removed: number }>('POST', '/api/downloads/clear'),
}
