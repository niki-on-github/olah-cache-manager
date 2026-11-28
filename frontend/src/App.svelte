<script lang="ts">
	import { onMount } from 'svelte'
	import { ModeWatcher, toggleMode } from 'mode-watcher'
	import Sun from '@lucide/svelte/icons/sun'
	import Moon from '@lucide/svelte/icons/moon'
	import RefreshCw from '@lucide/svelte/icons/refresh-cw'
	import HardDrive from '@lucide/svelte/icons/hard-drive'
	import Brush from '@lucide/svelte/icons/brush-cleaning'
	import Database from '@lucide/svelte/icons/database'
	import Download from '@lucide/svelte/icons/download'
	import { Toaster } from '$lib/components/ui/sonner'
	import { Button } from '$lib/components/ui/button'
	import * as Tabs from '$lib/components/ui/tabs'
	import CacheTable from '$lib/components/CacheTable.svelte'
	import DownloadForm from '$lib/components/DownloadForm.svelte'
	import JobCard from '$lib/components/JobCard.svelte'
	import Stat from '$lib/components/Stat.svelte'
	import Bar from '$lib/components/Bar.svelte'
	import { api, type Info, type ReposResponse } from '$lib/api'
	import { bytes, pct, rate } from '$lib/format'
	import { live } from '$lib/live.svelte'
	import { cn } from '$lib/utils'

	let info = $state<Info | null>(null)
	let repos = $state<ReposResponse | null>(null)
	let loading = $state(false)
	let loadError = $state<string | null>(null)

	const TAB_KEY = 'olah-cm.tab'
	let tab = $state('cache')
	// Underlined tab bar: big hit area, a primary-coloured bar under the active tab.
	const tabClass =
		'h-auto flex-none rounded-none px-4 py-2.5 text-base hover:bg-muted/50 data-[state=active]:after:bg-primary group-data-horizontal/tabs:after:bottom-[-1px] group-data-horizontal/tabs:after:h-[3px]'
	try {
		tab = localStorage.getItem(TAB_KEY) ?? 'cache'
	} catch {
		/* storage unavailable */
	}
	$effect(() => {
		try {
			localStorage.setItem(TAB_KEY, tab)
		} catch {
			/* ignore */
		}
	})

	async function refresh() {
		loading = true
		try {
			const [i, r] = await Promise.all([api.info(), api.repos()])
			info = i
			repos = r
			loadError = null
		} catch (e) {
			loadError = e instanceof Error ? e.message : String(e)
		} finally {
			loading = false
		}
	}

	onMount(() => {
		live.connect()
		void refresh()
	})

	// A finished download (or delete) changes the cache: reload the table.
	let seenVersion = 0
	$effect(() => {
		if (live.cacheVersion !== seenVersion) {
			seenVersion = live.cacheVersion
			void refresh()
		}
	})

	const totalSpeed = $derived(live.list.reduce((a, j) => a + (j.status === 'running' ? j.speed : 0), 0))
	const finishedCount = $derived(live.list.filter((j) => j.status === 'done' || j.status === 'cancelled').length)
	const limit = $derived(repos?.cache_size_limit ?? null)
	const usedOfLimit = $derived(limit && repos ? pct(repos.total, limit) : null)
</script>

<ModeWatcher defaultMode="system" />
<Toaster richColors position="bottom-right" />

<div class="mx-auto max-w-6xl px-4 py-8 sm:px-6">
	<header class="flex flex-wrap items-center justify-between gap-4">
		<div class="flex items-center gap-3">
			<div class="bg-primary text-primary-foreground grid size-9 place-items-center rounded-lg">
				<HardDrive class="size-5" />
			</div>
			<div>
				<h1 class="text-lg leading-tight font-semibold">olah cache manager</h1>
				<p class="text-muted-foreground text-xs">
					{#if info}
						mirror <span class="font-mono">{info.olah_url}</span> · cache
						<span class="font-mono">{info.repos_path}</span>
					{:else}
						&nbsp;
					{/if}
				</p>
			</div>
		</div>
		<div class="flex items-center gap-1">
			<span
				class="text-muted-foreground mr-2 inline-flex items-center gap-1.5 text-xs"
				title={live.connected ? 'Live updates connected' : 'Reconnecting…'}
			>
				<span class={cn('size-2 rounded-full', live.connected ? 'bg-success' : 'bg-warning animate-pulse')}></span>
				{live.connected ? 'live' : 'offline'}
			</span>
			<Button variant="ghost" size="icon" onclick={refresh} disabled={loading} aria-label="Refresh">
				<RefreshCw class={cn(loading && 'animate-spin')} />
			</Button>
			<Button variant="ghost" size="icon" onclick={toggleMode} aria-label="Toggle theme">
				<Sun class="scale-100 rotate-0 transition-all dark:scale-0 dark:-rotate-90" />
				<Moon class="absolute scale-0 rotate-90 transition-all dark:scale-100 dark:rotate-0" />
			</Button>
		</div>
	</header>

	{#if loadError}
		<div class="border-destructive/40 bg-destructive/10 text-destructive mt-6 rounded-lg border px-4 py-3 text-sm">
			Could not reach the manager API: {loadError}
		</div>
	{/if}

	<section class="mt-6 grid grid-cols-2 gap-3 lg:grid-cols-4">
		<Stat label="Cached repos" value={repos ? String(repos.repos.length) : '—'} />
		<Stat
			label="Cache size"
			value={repos ? bytes(repos.total) : '—'}
			hint={limit ? `of ${bytes(limit)} limit` : 'no limit configured here'}
		>
			{#if usedOfLimit !== null}
				<Bar value={usedOfLimit} tone={usedOfLimit > 90 ? 'destructive' : usedOfLimit > 75 ? 'warning' : 'info'} />
			{/if}
		</Stat>
		<Stat
			label="Disk free"
			value={info?.disk ? bytes(info.disk.free) : '—'}
			hint={info?.disk ? `of ${bytes(info.disk.total)}` : undefined}
		>
			{#if info?.disk}
				<Bar value={pct(info.disk.used, info.disk.total)} tone="muted" />
			{/if}
		</Stat>
		<Stat
			label="Downloads"
			value={String(live.activeCount)}
			hint={live.activeCount ? `active · ${rate(totalSpeed)}` : 'none active'}
		/>
	</section>

	<Tabs.Root bind:value={tab} class="mt-8">
		<Tabs.List variant="line" class="w-full justify-start gap-0 border-b p-0 group-data-horizontal/tabs:h-auto">
			<Tabs.Trigger value="cache" class={tabClass}><Database /> Cache</Tabs.Trigger>
			<Tabs.Trigger value="downloads" class={tabClass}>
				<Download /> Downloads
				{#if live.activeCount}
					<span class="bg-info text-background ml-1 rounded-full px-1.5 text-[0.65rem] font-semibold tabular-nums"
						>{live.activeCount}</span
					>
				{/if}
			</Tabs.Trigger>
		</Tabs.List>

		<Tabs.Content value="cache" class="mt-4">
			{#if info && !info.delete_enabled}
				<p class="text-muted-foreground mb-3 text-sm">
					Deletion is disabled. Set <code class="bg-muted rounded px-1">MANAGER_DELETE_ENABLED=true</code> to enable it.
				</p>
			{/if}
			<CacheTable repos={repos?.repos ?? []} deleteEnabled={info?.delete_enabled ?? false} onchange={refresh} />
		</Tabs.Content>

		<Tabs.Content value="downloads" class="mt-4 space-y-6">
			<DownloadForm {info} cacheTotal={repos?.total ?? 0} />

			<div class="space-y-3">
				<div class="flex items-center justify-between">
					<h2 class="text-sm font-semibold">
						Jobs <span class="text-muted-foreground font-normal">({live.list.length})</span>
					</h2>
					{#if finishedCount}
						<Button variant="ghost" size="sm" onclick={() => api.clearFinished()}>
							<Brush /> Clear finished ({finishedCount})
						</Button>
					{/if}
				</div>
				{#each live.list as job (job.id)}
					<JobCard {job} maxRetries={info?.download.max_retries ?? 0} />
				{:else}
					<div class="text-muted-foreground rounded-xl border border-dashed p-10 text-center text-sm">
						No downloads yet. Queue one above — progress shows up here live.
					</div>
				{/each}
			</div>
		</Tabs.Content>
	</Tabs.Root>
</div>
