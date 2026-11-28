<script lang="ts">
	import { toast } from 'svelte-sonner'
	import Trash2 from '@lucide/svelte/icons/trash-2'
	import LoaderCircle from '@lucide/svelte/icons/loader-circle'
	import ArrowUpDown from '@lucide/svelte/icons/arrow-up-down'
	import ArrowUp from '@lucide/svelte/icons/arrow-up'
	import ArrowDown from '@lucide/svelte/icons/arrow-down'
	import Search from '@lucide/svelte/icons/search'
	import Database from '@lucide/svelte/icons/database'
	import { Button } from '$lib/components/ui/button'
	import { Input } from '$lib/components/ui/input'
	import * as Table from '$lib/components/ui/table'
	import * as AlertDialog from '$lib/components/ui/alert-dialog'
	import { api, type CachedRepo } from '$lib/api'
	import { ago, bytes, datetime } from '$lib/format'
	import { live } from '$lib/live.svelte'

	let {
		repos,
		deleteEnabled,
		onchange,
	}: { repos: CachedRepo[]; deleteEnabled: boolean; onchange: () => void } = $props()

	type SortKey = 'name' | 'type' | 'size' | 'entries' | 'files' | 'mtime'
	let sortKey = $state<SortKey>('size')
	let asc = $state(false)
	let search = $state('')
	let pending = $state<CachedRepo | null>(null)
	let deleting = $state(false)

	const cols: { key: SortKey; label: string; num?: boolean }[] = [
		{ key: 'name', label: 'Repository' },
		{ key: 'type', label: 'Type' },
		{ key: 'size', label: 'Size', num: true },
		{ key: 'entries', label: 'Entries', num: true },
		{ key: 'files', label: 'Files', num: true },
		{ key: 'mtime', label: 'Last access', num: true },
	]

	function sortBy(k: SortKey) {
		if (sortKey === k) asc = !asc
		else {
			sortKey = k
			asc = k === 'name' || k === 'type'
		}
	}

	const rows = $derived.by(() => {
		const needle = search.trim().toLowerCase()
		const list = needle ? repos.filter((r) => `${r.org}/${r.repo}`.toLowerCase().includes(needle)) : [...repos]
		const val = (r: CachedRepo): string | number =>
			sortKey === 'name' ? `${r.org}/${r.repo}`.toLowerCase() : sortKey === 'type' ? r.type : r[sortKey]
		list.sort((a, b) => {
			const x = val(a)
			const y = val(b)
			const c = typeof x === 'number' ? x - (y as number) : String(x).localeCompare(String(y))
			return asc ? c : -c
		})
		return list
	})

	async function confirmDelete() {
		const r = pending
		if (!r) return
		deleting = true
		try {
			const res = await api.deleteRepo(r.type, r.org, r.repo)
			if (res.skipped_busy)
				toast.warning(`Freed ${bytes(res.freed)} from ${r.org}/${r.repo}`, {
					description: `${res.skipped_busy} entr${res.skipped_busy === 1 ? 'y was' : 'ies were'} in use by olah and kept.`,
				})
			else toast.success(`Deleted ${r.org}/${r.repo}`, { description: `Freed ${bytes(res.freed)}` })
			onchange()
		} catch (e) {
			toast.error('Delete failed', { description: e instanceof Error ? e.message : String(e) })
		} finally {
			deleting = false
			pending = null
		}
	}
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
				{#each rows as r (`${r.type}/${r.org}/${r.repo}`)}
					<Table.Row>
						<Table.Cell class="font-mono font-medium break-all whitespace-normal">{r.org}/{r.repo}</Table.Cell>
						<Table.Cell>
							<span class="text-muted-foreground bg-muted rounded px-1.5 py-0.5 text-[0.7rem] uppercase">{r.type}</span>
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
								title={deleteEnabled ? 'Evict from cache' : 'Deletion disabled (MANAGER_DELETE_ENABLED)'}
								onclick={() => (pending = r)}
							>
								<Trash2 />
							</Button>
						</Table.Cell>
					</Table.Row>
				{:else}
					<Table.Row>
						<Table.Cell colspan={7} class="text-muted-foreground py-10 text-center">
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
			<AlertDialog.Title>Evict {pending?.org}/{pending?.repo}?</AlertDialog.Title>
			<AlertDialog.Description>
				Removes {bytes(pending?.size)} of cached files and API metadata. Entries olah is using right now are skipped. olah
				re-downloads the repo on its next request.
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
