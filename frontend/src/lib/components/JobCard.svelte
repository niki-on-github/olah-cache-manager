<script lang="ts">
	import { toast } from 'svelte-sonner'
	import Pause from '@lucide/svelte/icons/pause'
	import Play from '@lucide/svelte/icons/play'
	import Square from '@lucide/svelte/icons/square'
	import RotateCcw from '@lucide/svelte/icons/rotate-ccw'
	import Trash2 from '@lucide/svelte/icons/trash-2'
	import ChevronDown from '@lucide/svelte/icons/chevron-down'
	import GitCommit from '@lucide/svelte/icons/git-commit-horizontal'
	import { Button } from '$lib/components/ui/button'
	import { Input } from '$lib/components/ui/input'
	import StatusBadge from './StatusBadge.svelte'
	import Bar from './Bar.svelte'
	import { api, type Job, type JobFile } from '$lib/api'
	import { live } from '$lib/live.svelte'
	import { ago, bytes, duration, pct, rate } from '$lib/format'
	import { matcher } from '$lib/glob'
	import { cn } from '$lib/utils'

	let { job, maxRetries }: { job: Job; maxRetries: number } = $props()

	let open = $state(false)
	let filter = $state('')
	let busy = $state(false)

	const active = $derived(['queued', 'resolving', 'running'].includes(job.status))
	const progress = $derived(pct(job.done_bytes, job.total_bytes))
	const tone = $derived(
		job.status === 'done'
			? 'success'
			: job.status === 'failed'
				? 'destructive'
				: job.status === 'partial' || job.status === 'paused' || job.counts.retrying > 0
					? 'warning'
					: job.status === 'cancelled'
						? 'muted'
						: 'info',
	)

	function toggle() {
		open = !open
		open ? live.watch(job.id) : live.unwatch(job.id)
	}

	const ORDER: Record<string, number> = { downloading: 0, retrying: 1, failed: 2, pending: 3, done: 4 }
	const files = $derived.by((): JobFile[] => {
		const map = live.files[job.id]
		if (!map) return []
		const m = matcher(filter)
		return Object.values(map)
			.filter((f) => m(f.path))
			.sort((a, b) => ORDER[a.status] - ORDER[b.status] || a.path.localeCompare(b.path))
	})

	async function act(action: 'pause' | 'resume' | 'cancel' | 'retry') {
		busy = true
		try {
			await api.control(job.id, action)
		} catch (e) {
			toast.error(`Could not ${action}`, { description: e instanceof Error ? e.message : String(e) })
		} finally {
			busy = false
		}
	}

	async function remove() {
		busy = true
		try {
			await api.removeJob(job.id)
		} catch (e) {
			toast.error('Could not remove', { description: e instanceof Error ? e.message : String(e) })
			busy = false
		}
	}

	const selectionLabel = $derived.by(() => {
		const s = job.selection
		if (s.files) return s.files.length === 1 ? s.files[0] : `${s.files.length} selected files`
		const parts = ['whole repo']
		if (s.include.length) parts.push(`include ${s.include.join(', ')}`)
		if (s.exclude.length) parts.push(`exclude ${s.exclude.join(', ')}`)
		return parts.join(' · ')
	})
</script>

<div class="bg-card rounded-xl border">
	<div class="space-y-3 p-4">
		<div class="flex flex-wrap items-start gap-x-3 gap-y-2">
			<div class="min-w-0 flex-1">
				<div class="flex flex-wrap items-center gap-2">
					<span class="font-mono font-semibold break-all">{job.org}/{job.repo}</span>
					<span class="text-muted-foreground bg-muted rounded px-1.5 py-0.5 text-[0.7rem] uppercase">{job.rtype}</span>
					<StatusBadge status={job.status} />
				</div>
				<div class="text-muted-foreground mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs">
					<span class="inline-flex items-center gap-1">
						<GitCommit class="size-3.5" />
						<span class="font-mono">{job.revision}{job.sha ? ` @ ${job.sha.slice(0, 10)}` : ''}</span>
					</span>
					<span class="truncate">{selectionLabel}</span>
					<span title={new Date(job.created_at * 1000).toLocaleString()}>added {ago(job.created_at, live.now)}</span>
				</div>
			</div>
			<div class="flex items-center gap-1">
				{#if job.status === 'running' || job.status === 'resolving' || job.status === 'queued'}
					<Button variant="ghost" size="sm" disabled={busy} onclick={() => act('pause')}><Pause /> Pause</Button>
				{/if}
				{#if job.status === 'paused'}
					<Button variant="ghost" size="sm" disabled={busy} onclick={() => act('resume')}><Play /> Resume</Button>
				{/if}
				{#if active || job.status === 'paused'}
					<Button variant="ghost" size="sm" disabled={busy} onclick={() => act('cancel')}><Square /> Cancel</Button>
				{/if}
				{#if job.status === 'partial' || job.status === 'failed' || job.status === 'cancelled'}
					<Button variant="ghost" size="sm" disabled={busy} onclick={() => act('retry')}>
						<RotateCcw /> {job.status === 'cancelled' ? 'Restart' : 'Retry failed'}
					</Button>
				{/if}
				{#if !active}
					<Button variant="ghost" size="icon" class="text-muted-foreground" disabled={busy} onclick={remove} aria-label="Remove">
						<Trash2 />
					</Button>
				{/if}
			</div>
		</div>

		<Bar value={job.status === 'done' ? 100 : progress} {tone} active={job.status === 'running'} />

		<div class="text-muted-foreground flex flex-wrap items-center gap-x-4 gap-y-1 text-xs tabular-nums">
			<span>
				<span class="text-foreground font-medium">{bytes(job.done_bytes)}</span> / {bytes(job.total_bytes)}
				{#if job.unknown_sizes}<span title="files with unknown size">+{job.unknown_sizes}?</span>{/if}
				· {progress.toFixed(job.status === 'done' ? 0 : 1)}%
			</span>
			<span>{job.counts.done}/{job.counts.total} files</span>
			{#if job.status === 'running'}
				<span>{rate(job.speed)}</span>
				<span>ETA {duration(job.eta)}</span>
			{/if}
			{#if job.counts.downloading}<span class="text-info">{job.counts.downloading} active</span>{/if}
			{#if job.counts.retrying}<span class="text-warning">{job.counts.retrying} retrying</span>{/if}
			{#if job.counts.failed}<span class="text-destructive">{job.counts.failed} failed</span>{/if}
			{#if job.finished_at && job.started_at}
				<span>took {duration(job.finished_at - job.started_at)}</span>
			{/if}
		</div>

		{#if job.error}
			<p
				class={cn(
					'rounded-md px-2.5 py-1.5 text-xs break-words',
					job.status === 'failed' ? 'bg-destructive/10 text-destructive' : 'bg-warning/10 text-foreground',
				)}
			>
				{job.error}
			</p>
		{/if}
	</div>

	{#if job.counts.total > 0}
		<button
			class="text-muted-foreground hover:bg-muted/50 flex w-full items-center gap-1.5 border-t px-4 py-2 text-xs font-medium"
			onclick={toggle}
		>
			<ChevronDown class={cn('size-3.5 transition-transform', open && 'rotate-180')} />
			{open ? 'Hide' : 'Show'} files
		</button>
	{/if}

	{#if open}
		<div class="border-t">
			{#if job.counts.total > 8}
				<div class="p-2">
					<Input bind:value={filter} placeholder="Filter files" class="h-7 max-w-xs text-xs" />
				</div>
			{/if}
			<div class="max-h-96 overflow-auto">
				{#each files.slice(0, 300) as f (f.path)}
					<div class="hover:bg-muted/40 grid grid-cols-[auto_1fr_auto] items-center gap-x-3 gap-y-1 border-t px-4 py-2 first:border-t-0">
						<StatusBadge status={f.status} compact />
						<div class="min-w-0">
							<div class="truncate font-mono text-xs" title={f.path}>{f.path}</div>
							{#if f.status === 'downloading' || (f.status === 'retrying' && f.done > 0)}
								<Bar
									class="mt-1 h-1"
									value={pct(f.done, f.size ?? 0)}
									tone={f.status === 'retrying' ? 'warning' : 'info'}
									active={f.status === 'downloading'}
								/>
							{/if}
							{#if f.error}
								<div class={cn('mt-0.5 text-[0.7rem] break-words', f.status === 'failed' ? 'text-destructive' : 'text-warning')}>
									{f.error}
									{#if f.status === 'retrying' && f.next_retry_at}
										— retry {f.attempts}/{maxRetries} in {duration(f.next_retry_at - live.now)}
									{/if}
								</div>
							{/if}
						</div>
						<div class="text-muted-foreground text-right text-xs whitespace-nowrap tabular-nums">
							{#if f.status === 'downloading'}
								{bytes(f.done)} / {bytes(f.size)} · {rate(f.speed)}
							{:else if f.status === 'done'}
								{bytes(f.size)}
							{:else}
								{f.done ? `${bytes(f.done)} / ` : ''}{bytes(f.size)}
							{/if}
							{#if f.attempts > 0 && f.status !== 'retrying'}
								<div class="text-[0.7rem]">{f.attempts} attempt{f.attempts === 1 ? '' : 's'}</div>
							{/if}
						</div>
					</div>
				{:else}
					<p class="text-muted-foreground p-4 text-center text-xs">{live.files[job.id] ? 'No matching files' : 'Loading…'}</p>
				{/each}
				{#if files.length > 300}
					<p class="text-muted-foreground border-t p-2 text-center text-xs">Showing 300 of {files.length}; use the filter.</p>
				{/if}
			</div>
		</div>
	{/if}
</div>
