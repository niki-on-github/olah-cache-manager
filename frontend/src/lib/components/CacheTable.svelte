<script lang="ts">
	import { toast } from 'svelte-sonner'
	import { SvelteSet } from 'svelte/reactivity'
	import Trash2 from '@lucide/svelte/icons/trash-2'
	import LoaderCircle from '@lucide/svelte/icons/loader-circle'
	import ArrowUpDown from '@lucide/svelte/icons/arrow-up-down'
	import ArrowUp from '@lucide/svelte/icons/arrow-up'
	import ArrowDown from '@lucide/svelte/icons/arrow-down'
	import ChevronRight from '@lucide/svelte/icons/chevron-right'
	import Copy from '@lucide/svelte/icons/copy'
	import Eraser from '@lucide/svelte/icons/eraser'
	import GitCommit from '@lucide/svelte/icons/git-commit-horizontal'
	import Search from '@lucide/svelte/icons/search'
	import Database from '@lucide/svelte/icons/database'
	import { Button } from '$lib/components/ui/button'
	import { Input } from '$lib/components/ui/input'
	import * as Table from '$lib/components/ui/table'
	import * as AlertDialog from '$lib/components/ui/alert-dialog'
	import { api, type CachedRepo, type CachedRevision } from '$lib/api'
	import { ago, bytes, datetime } from '$lib/format'
	import { live } from '$lib/live.svelte'

	let {
		repos,
		deleteEnabled,
		onchange,
	}: { repos: CachedRepo[]; deleteEnabled: boolean; onchange: () => void } = $props()

	type SortKey = 'name' | 'type' | 'revs' | 'size' | 'entries' | 'files' | 'mtime'
	let sortKey = $state<SortKey>('size')
	let asc = $state(false)
	let search = $state('')
	/** what the confirm dialog evicts: the whole repo (revs = null) or some of its revisions */
	let pending = $state<{ repo: CachedRepo; revs: CachedRevision[] | null } | null>(null)
	let deleting = $state(false)
	const expanded = new SvelteSet<string>()

	const cols: { key: SortKey; label: string; num?: boolean }[] = [
		{ key: 'name', label: 'Repository' },
		{ key: 'type', label: 'Type' },
		{ key: 'revs', label: 'Revisions', num: true },
		{ key: 'size', label: 'Size', num: true },
		{ key: 'entries', label: 'Entries', num: true },
		{ key: 'files', label: 'Files', num: true },
		{ key: 'mtime', label: 'Last access', num: true },
	]
	const COLSPAN = cols.length + 1

	const keyOf = (r: CachedRepo) => `${r.type}/${r.org}/${r.repo}`
	const short = (sha: string) => sha.slice(0, 10)

	function sortBy(k: SortKey) {
		if (sortKey === k) asc = !asc
		else {
			sortKey = k
			asc = k === 'name' || k === 'type'
		}
	}

	function toggle(r: CachedRepo) {
		const k = keyOf(r)
		if (expanded.has(k)) expanded.delete(k)
		else expanded.add(k)
	}

	const rows = $derived.by(() => {
		const needle = search.trim().toLowerCase()
		const list = needle ? repos.filter((r) => `${r.org}/${r.repo}`.toLowerCase().includes(needle)) : [...repos]
		const val = (r: CachedRepo): string | number =>
			sortKey === 'name'
				? `${r.org}/${r.repo}`.toLowerCase()
				: sortKey === 'type'
					? r.type
					: sortKey === 'revs'
						? r.revisions.length
						: r[sortKey]
		list.sort((a, b) => {
			const x = val(a)
			const y = val(b)
			const c = typeof x === 'number' ? x - (y as number) : String(x).localeCompare(String(y))
			return asc ? c : -c
		})
		return list
	})

	/** The newest revision by commit date (the backend sorts newest first); null if no dates are known. */
	function latestSha(r: CachedRepo): string | null {
		return r.revisions.find((v) => v.date != null)?.sha ?? null
	}

	/** Revisions "prune" removes: everything but the newest commit and anything a branch/tag points at. */
	function prunable(r: CachedRepo): CachedRevision[] {
		if (r.revisions.length < 2) return []
		const latest = latestSha(r)
		if (latest == null && r.revisions.every((v) => v.refs.length === 0)) return []
		return r.revisions.filter((v) => v.sha !== latest && v.refs.length === 0)
	}

	async function copy(sha: string) {
		try {
			await navigator.clipboard.writeText(sha)
			toast.success('Copied commit SHA', { description: sha })
		} catch {
			toast.error('Copy failed', { description: sha })
		}
	}

	const sum = (revs: CachedRevision[]) => revs.reduce((n, v) => n + v.size, 0)

	async function confirmDelete() {
		const p = pending
		if (!p) return
		const { repo: r, revs } = p
		const name = `${r.org}/${r.repo}`
		const what = revs
			? revs.length === 1
				? `${name}@${short(revs[0].sha)}`
				: `${revs.length} revisions of ${name}`
			: name
		deleting = true
		try {
			const res = await api.deleteRepo(r.type, r.org, r.repo, revs ? revs.map((v) => v.sha) : null)
			if (res.skipped_busy)
				toast.warning(`Freed ${bytes(res.freed)} from ${what}`, {
					description: `${res.skipped_busy} entr${res.skipped_busy === 1 ? 'y was' : 'ies were'} in use by olah and kept.`,
				})
			else toast.success(`Deleted ${what}`, { description: `Freed ${bytes(res.freed)}` })
			onchange()
		} catch (e) {
			toast.error('Delete failed', { description: e instanceof Error ? e.message : String(e) })
		} finally {
			deleting = false
			pending = null
		}
	}

	const pendingRefs = $derived(pending?.revs?.flatMap((v) => v.refs) ?? [])
	const disabledTitle = 'Deletion disabled (MANAGER_DELETE_ENABLED)'
</script>

<div class="space-y-3">
	<div class="relative max-w-sm">
		<Search class="text-muted-foreground absolute top-1/2 left-2.5 size-4 -translate-y-1/2" />
		<Input bind:value={search} placeholder="Search repos" class="pl-8" />
	</div>

	<div class="bg-card overflow-x-auto rounded-xl border">
		<Table.Root>
			<Table.Header>
				<Table.Row>
					{#each cols as c (c.key)}
						<Table.Head class={c.num ? 'text-right' : ''}>
							<button
								class="hover:text-foreground inline-flex items-center gap-1 whitespace-nowrap"
								onclick={() => sortBy(c.key)}
							>
								{c.label}
								{#if sortKey === c.key}
									{#if asc}<ArrowUp class="size-3.5" />{:else}<ArrowDown class="size-3.5" />{/if}
								{:else}
									<ArrowUpDown class="size-3.5 opacity-40" />
								{/if}
							</button>
						</Table.Head>
					{/each}
					<Table.Head class="w-12"></Table.Head>
				</Table.Row>
			</Table.Header>
			<Table.Body>
				{#each rows as r (keyOf(r))}
					{@const open = expanded.has(keyOf(r))}
					{@const hasRevs = r.revisions.length > 0}
					<Table.Row data-state={open ? 'selected' : undefined}>
						<Table.Cell class="font-mono font-medium break-all whitespace-normal">
							<div class="flex items-start gap-1">
								<button
									class="text-muted-foreground hover:text-foreground -ml-1 shrink-0 rounded p-0.5 disabled:invisible"
									disabled={!hasRevs}
									aria-expanded={open}
									aria-label={open ? 'Hide revisions' : 'Show revisions'}
									onclick={() => toggle(r)}
								>
									<ChevronRight class="size-4 transition-transform {open ? 'rotate-90' : ''}" />
								</button>
								<span>{r.org}/{r.repo}</span>
							</div>
						</Table.Cell>
						<Table.Cell>
							<span class="text-muted-foreground bg-muted rounded px-1.5 py-0.5 text-[0.7rem] uppercase">{r.type}</span>
						</Table.Cell>
						<Table.Cell class="text-right tabular-nums">
							{#if hasRevs}
								<button
									class="hover:text-foreground {r.revisions.length > 1
										? 'font-medium text-amber-600 dark:text-amber-400'
										: 'text-muted-foreground'}"
									title={r.revisions.length > 1 ? 'More than one revision cached' : undefined}
									onclick={() => toggle(r)}
								>
									{r.revisions.length}
								</button>
							{:else}
								<span class="text-muted-foreground">—</span>
							{/if}
						</Table.Cell>
						<Table.Cell class="text-right tabular-nums">{bytes(r.size)}</Table.Cell>
						<Table.Cell class="text-muted-foreground text-right tabular-nums">{r.entries}</Table.Cell>
						<Table.Cell class="text-muted-foreground text-right tabular-nums">{r.files}</Table.Cell>
						<Table.Cell class="text-muted-foreground text-right tabular-nums" title={datetime(r.mtime)}>
							{ago(r.mtime, live.now)}
						</Table.Cell>
						<Table.Cell class="text-right">
							<Button
								variant="ghost"
								size="icon"
								class="text-muted-foreground hover:text-destructive"
								disabled={!deleteEnabled}
								title={deleteEnabled ? 'Evict whole repo from cache' : disabledTitle}
								onclick={() => (pending = { repo: r, revs: null })}
							>
								<Trash2 />
							</Button>
						</Table.Cell>
					</Table.Row>
					{#if open && hasRevs}
						{@const latest = latestSha(r)}
						{@const prune = prunable(r)}
						<Table.Row class="bg-muted/30 hover:bg-muted/30">
							<Table.Cell colspan={COLSPAN} class="p-0">
								<div class="space-y-2 py-3 pr-2 pl-8">
									<div class="flex flex-wrap items-center justify-between gap-2">
										<p class="text-muted-foreground text-xs">
											{r.revisions.length} cached revision{r.revisions.length === 1 ? '' : 's'}
											· {bytes(sum(r.revisions))} of file data
										</p>
										{#if prune.length}
											<Button
												variant="outline"
												size="sm"
												disabled={!deleteEnabled}
												title={deleteEnabled
													? 'Keep the newest revision and those a branch or tag points at'
													: disabledTitle}
												onclick={() => (pending = { repo: r, revs: prune })}
											>
												<Eraser />
												Prune {prune.length} old revision{prune.length === 1 ? '' : 's'} · {bytes(sum(prune))}
											</Button>
										{/if}
									</div>
									<Table.Root class="text-xs">
										<Table.Header>
											<Table.Row class="hover:bg-transparent">
												<Table.Head class="h-8">Revision</Table.Head>
												<Table.Head class="h-8">Commit date</Table.Head>
												<Table.Head class="h-8 text-right">Size</Table.Head>
												<Table.Head class="h-8 text-right">Files</Table.Head>
												<Table.Head class="h-8 text-right">Last access</Table.Head>
												<Table.Head class="h-8 w-10"></Table.Head>
											</Table.Row>
										</Table.Header>
										<Table.Body>
											{#each r.revisions as v (v.sha)}
												<Table.Row class="hover:bg-muted/50">
													<Table.Cell class="py-1.5">
														<div class="flex flex-wrap items-center gap-1.5">
															<GitCommit class="text-muted-foreground size-3.5" />
															<button
																class="hover:text-foreground inline-flex items-center gap-1 font-mono"
																title="Copy {v.sha}"
																onclick={() => copy(v.sha)}
															>
																{short(v.sha)}
																<Copy class="size-3 opacity-40" />
															</button>
															{#if v.sha === latest}
																<span
																	class="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[0.65rem] font-medium text-emerald-700 uppercase dark:text-emerald-400"
																	title="Newest cached revision by commit date"
																>
																	latest
																</span>
															{/if}
															{#each v.refs as ref (ref)}
																<span
																	class="bg-primary/10 text-primary rounded px-1.5 py-0.5 font-mono text-[0.65rem]"
																	title="Cached ref '{ref}' points at this revision"
																>
																	{ref}
																</span>
															{/each}
														</div>
													</Table.Cell>
													<Table.Cell class="py-1.5" title={v.date ? datetime(v.date) : undefined}>
														{#if v.date}
															{datetime(v.date)}
															<span class="text-muted-foreground">· {ago(v.date, live.now)}</span>
														{:else}
															<span class="text-muted-foreground" title="No cached revision metadata for this commit">
																unknown
															</span>
														{/if}
													</Table.Cell>
													<Table.Cell class="py-1.5 text-right tabular-nums">{bytes(v.size)}</Table.Cell>
													<Table.Cell class="text-muted-foreground py-1.5 text-right tabular-nums">{v.files}</Table.Cell>
													<Table.Cell
														class="text-muted-foreground py-1.5 text-right tabular-nums"
														title={datetime(v.mtime)}
													>
														{ago(v.mtime, live.now)}
													</Table.Cell>
													<Table.Cell class="py-1 text-right">
														<Button
															variant="ghost"
															size="icon-sm"
															class="text-muted-foreground hover:text-destructive"
															disabled={!deleteEnabled}
															title={deleteEnabled ? 'Evict this revision' : disabledTitle}
															onclick={() => (pending = { repo: r, revs: [v] })}
														>
															<Trash2 />
														</Button>
													</Table.Cell>
												</Table.Row>
											{/each}
										</Table.Body>
									</Table.Root>
								</div>
							</Table.Cell>
						</Table.Row>
					{/if}
				{:else}
					<Table.Row>
						<Table.Cell colspan={COLSPAN} class="text-muted-foreground py-10 text-center">
							<Database class="mx-auto mb-2 size-6 opacity-50" />
							{search ? 'No repos match.' : 'The cache is empty.'}
						</Table.Cell>
					</Table.Row>
				{/each}
			</Table.Body>
		</Table.Root>
	</div>
</div>

<AlertDialog.Root open={pending !== null} onOpenChange={(o) => !o && !deleting && (pending = null)}>
	<AlertDialog.Content>
		<AlertDialog.Header>
			<AlertDialog.Title>
				{#if !pending?.revs}
					Evict {pending?.repo.org}/{pending?.repo.repo}?
				{:else if pending.revs.length === 1}
					Evict revision {short(pending.revs[0].sha)}?
				{:else}
					Evict {pending.revs.length} old revisions?
				{/if}
			</AlertDialog.Title>
			<AlertDialog.Description>
				{#if !pending?.revs}
					Removes {bytes(pending?.repo.size)} of cached files and API metadata. Entries olah is using right now are
					skipped. olah re-downloads the repo on its next request.
				{:else}
					<span class="block">
						Removes {bytes(sum(pending.revs))} of
						<span class="font-mono">{pending.repo.org}/{pending.repo.repo}</span>
						({pending.revs.map((v) => short(v.sha)).join(', ')}). Other revisions stay cached. Entries olah is using right
						now are skipped.
					</span>
					{#if pendingRefs.length}
						<span class="mt-2 block font-medium text-amber-600 dark:text-amber-400">
							{pendingRefs.join(', ')}
							{pendingRefs.length === 1 ? 'points' : 'point'} at this revision: olah downloads it again on the next request
							for {pendingRefs.length === 1 ? 'it' : 'them'}.
						</span>
					{/if}
				{/if}
			</AlertDialog.Description>
		</AlertDialog.Header>
		<AlertDialog.Footer>
			<AlertDialog.Cancel disabled={deleting}>Cancel</AlertDialog.Cancel>
			<AlertDialog.Action variant="destructive" disabled={deleting} onclick={confirmDelete}>
				{#if deleting}
					<LoaderCircle class="animate-spin" /> Evicting…
				{:else}
					<Trash2 /> Evict
				{/if}
			</AlertDialog.Action>
		</AlertDialog.Footer>
	</AlertDialog.Content>
</AlertDialog.Root>
