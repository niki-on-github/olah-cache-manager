<script lang="ts">
	import { SvelteSet } from 'svelte/reactivity'
	import { toast } from 'svelte-sonner'
	import Download from '@lucide/svelte/icons/download'
	import FolderTree from '@lucide/svelte/icons/folder-tree'
	import FileIcon from '@lucide/svelte/icons/file'
	import Package from '@lucide/svelte/icons/package'
	import TriangleAlert from '@lucide/svelte/icons/triangle-alert'
	import LoaderCircle from '@lucide/svelte/icons/loader-circle'
	import ListTree from '@lucide/svelte/icons/list-tree'
	import { Button } from '$lib/components/ui/button'
	import { Input } from '$lib/components/ui/input'
	import { Label } from '$lib/components/ui/label'
	import { Checkbox } from '$lib/components/ui/checkbox'
	import * as Select from '$lib/components/ui/select'
	import * as Tabs from '$lib/components/ui/tabs'
	import * as Card from '$lib/components/ui/card'
	import { api, ApiError, type FilesResponse, type Info, type RepoType } from '$lib/api'
	import { bytes } from '$lib/format'
	import { matcher } from '$lib/glob'

	let { info, cacheTotal }: { info: Info | null; cacheTotal: number } = $props()

	type Mode = 'repo' | 'select' | 'file'
	const TYPES: { value: RepoType; label: string }[] = [
		{ value: 'models', label: 'Model' },
		{ value: 'datasets', label: 'Dataset' },
		{ value: 'spaces', label: 'Space' },
	]

	let ref = $state('')
	let rtype = $state<RepoType>('models')
	let revision = $state('main')
	let mode = $state<Mode>('repo')
	let singlePath = $state('')
	let include = $state('')
	let exclude = $state('')
	let filter = $state('')

	let org = $state('')
	let repo = $state('')
	let parseError = $state<string | null>(null)

	let listing = $state<FilesResponse | null>(null)
	let listingKey = $state('')
	let listing_loading = $state(false)
	let listingError = $state<string | null>(null)
	const selected = new SvelteSet<string>()
	let submitting = $state(false)

	const key = $derived(org && repo ? `${rtype}/${org}/${repo}@${revision}` : '')
	const listingFresh = $derived(listing !== null && listingKey === key)

	// Parse the reference (org/repo or pasted HF URL) as the user types.
	let parseTimer: ReturnType<typeof setTimeout> | undefined
	function onRefInput() {
		clearTimeout(parseTimer)
		parseTimer = setTimeout(parseNow, 250)
	}
	// Only re-apply a parsed reference when the text (or type) actually changed, so
	// blurring the field does not undo a mode the user picked after pasting a URL.
	let lastParsed = ''
	async function parseNow() {
		const text = ref.trim()
		const sig = `${rtype}|${text}`
		if (sig === lastParsed) return
		lastParsed = sig
		if (!text) {
			org = repo = ''
			parseError = null
			return
		}
		try {
			const r = await api.parse(text, rtype)
			org = r.org
			repo = r.repo
			rtype = r.rtype
			if (r.revision) revision = r.revision
			if (r.path) {
				mode = 'file'
				singlePath = r.path
			}
			lastParsed = `${rtype}|${text}` // rtype may have come from the URL
			parseError = null
		} catch (e) {
			org = repo = ''
			parseError = e instanceof Error ? e.message : String(e)
		}
	}

	async function loadFiles() {
		if (!key) return
		listing_loading = true
		listingError = null
		const k = key
		try {
			const res = await api.files(rtype, org, repo, revision)
			listing = res
			listingKey = k
			selected.clear()
		} catch (e) {
			listing = null
			listingError = e instanceof ApiError ? e.message : String(e)
		} finally {
			listing_loading = false
		}
	}

	// Picking files needs the listing; fetch it as soon as that mode is opened.
	$effect(() => {
		if (mode === 'select' && key && !listingFresh && !listing_loading && !listingError) void loadFiles()
	})
	$effect(() => {
		void key
		listingError = null
	})

	const patterns = (s: string) =>
		s
			.split(/[,\s]+/)
			.map((p) => p.trim())
			.filter(Boolean)

	const repoModeFiles = $derived.by(() => {
		if (!listingFresh || !listing) return null
		const inc = patterns(include).map(matcher)
		const exc = patterns(exclude).map(matcher)
		return listing.files.filter(
			(f) => (inc.length === 0 || inc.some((m) => m(f.path))) && !exc.some((m) => m(f.path)),
		)
	})

	const visibleFiles = $derived.by(() => {
		if (!listingFresh || !listing) return []
		const m = matcher(filter)
		return listing.files.filter((f) => m(f.path))
	})

	const estimate = $derived.by((): { bytes: number; files: number; unknown: number } | null => {
		if (mode === 'repo') {
			if (!repoModeFiles) return null
			return {
				bytes: repoModeFiles.reduce((a, f) => a + (f.size ?? 0), 0),
				files: repoModeFiles.length,
				unknown: repoModeFiles.filter((f) => f.size == null).length,
			}
		}
		if (mode === 'select') {
			if (!listingFresh || !listing) return null
			const chosen = listing.files.filter((f) => selected.has(f.path))
			return {
				bytes: chosen.reduce((a, f) => a + (f.size ?? 0), 0),
				files: chosen.length,
				unknown: chosen.filter((f) => f.size == null).length,
			}
		}
		const f = listingFresh ? listing?.files.find((x) => x.path === singlePath) : undefined
		return f ? { bytes: f.size ?? 0, files: 1, unknown: f.size == null ? 1 : 0 } : null
	})

	const warnings = $derived.by(() => {
		const out: string[] = []
		if (!estimate || !info) return out
		if (info.disk && estimate.bytes > info.disk.free)
			out.push(`Needs ${bytes(estimate.bytes)} but only ${bytes(info.disk.free)} is free on the cache volume.`)
		if (info.cache_size_limit && cacheTotal + estimate.bytes > info.cache_size_limit)
			out.push(
				`Cache would grow to ${bytes(cacheTotal + estimate.bytes)}, over the ${bytes(info.cache_size_limit)} limit — olah will prune other repos (LRU) on its next scan.`,
			)
		return out
	})

	const canSubmit = $derived(
		!!key &&
			!submitting &&
			(mode === 'repo' || (mode === 'select' && selected.size > 0) || (mode === 'file' && singlePath.trim() !== '')),
	)

	function toggleAll(on: boolean) {
		for (const f of visibleFiles) on ? selected.add(f.path) : selected.delete(f.path)
	}
	const allVisibleSelected = $derived(visibleFiles.length > 0 && visibleFiles.every((f) => selected.has(f.path)))
	const someVisibleSelected = $derived(!allVisibleSelected && visibleFiles.some((f) => selected.has(f.path)))

	async function submit(e: Event) {
		e.preventDefault()
		if (!canSubmit) return
		submitting = true
		try {
			const files = mode === 'repo' ? null : mode === 'select' ? [...selected] : [singlePath.trim()]
			await api.createJob({
				rtype,
				org,
				repo,
				revision: revision.trim() || 'main',
				files,
				include: mode === 'repo' ? patterns(include) : [],
				exclude: mode === 'repo' ? patterns(exclude) : [],
			})
			toast.success(`Queued ${org}/${repo}`, {
				description: mode === 'repo' ? 'whole repository' : `${files!.length} file(s)`,
			})
			if (mode === 'select') selected.clear()
		} catch (err) {
			toast.error('Could not queue download', { description: err instanceof Error ? err.message : String(err) })
		} finally {
			submitting = false
		}
	}

	const MAX_ROWS = 500
</script>

<Card.Root>
	<Card.Header>
		<Card.Title class="flex items-center gap-2"><Download class="size-4" /> New download</Card.Title>
		<Card.Description>
			Files are fetched through the olah mirror, so they land in its cache exactly as a normal client request would.
		</Card.Description>
	</Card.Header>
	<Card.Content>
		<form class="space-y-5" onsubmit={submit}>
			<div class="grid gap-3 sm:grid-cols-[1fr_9rem_10rem]">
				<div class="space-y-1.5">
					<Label for="ref">Repository</Label>
					<Input
						id="ref"
						bind:value={ref}
						oninput={onRefInput}
						onblur={parseNow}
						placeholder="org/repo or https://huggingface.co/…"
						autocomplete="off"
						spellcheck={false}
						class="font-mono"
					/>
					{#if parseError}
						<p class="text-destructive text-xs">{parseError}</p>
					{:else if key}
						<p class="text-muted-foreground text-xs">
							<span class="font-mono">{org}/{repo}</span> · {rtype}
						</p>
					{/if}
				</div>
				<div class="space-y-1.5">
					<Label>Type</Label>
					<Select.Root type="single" bind:value={rtype} onValueChange={() => ref && parseNow()}>
						<Select.Trigger class="w-full">{TYPES.find((t) => t.value === rtype)?.label}</Select.Trigger>
						<Select.Content>
							{#each TYPES as t (t.value)}
								<Select.Item value={t.value} label={t.label}>{t.label}</Select.Item>
							{/each}
						</Select.Content>
					</Select.Root>
				</div>
				<div class="space-y-1.5">
					<Label for="rev">Revision</Label>
					<Input id="rev" bind:value={revision} placeholder="main" class="font-mono" spellcheck={false} />
				</div>
			</div>

			<Tabs.Root bind:value={mode}>
				<Tabs.List>
					<Tabs.Trigger value="repo"><Package class="size-3.5" /> Whole repo</Tabs.Trigger>
					<Tabs.Trigger value="select"><FolderTree class="size-3.5" /> Select files</Tabs.Trigger>
					<Tabs.Trigger value="file"><FileIcon class="size-3.5" /> Single file</Tabs.Trigger>
				</Tabs.List>

				<Tabs.Content value="repo" class="mt-3 space-y-3">
					<div class="grid gap-3 sm:grid-cols-2">
						<div class="space-y-1.5">
							<Label for="inc">Include <span class="text-muted-foreground font-normal">(optional)</span></Label>
							<Input id="inc" bind:value={include} placeholder="*.safetensors, *.json" class="font-mono" />
						</div>
						<div class="space-y-1.5">
							<Label for="exc">Exclude <span class="text-muted-foreground font-normal">(optional)</span></Label>
							<Input id="exc" bind:value={exclude} placeholder="*.bin, *.h5, *.onnx" class="font-mono" />
						</div>
					</div>
					<div class="flex items-center gap-2">
						<Button type="button" variant="outline" size="sm" disabled={!key || listing_loading} onclick={loadFiles}>
							{#if listing_loading}<LoaderCircle class="size-3.5 animate-spin" />{:else}<ListTree
									class="size-3.5"
								/>{/if}
							Preview files &amp; size
						</Button>
						{#if repoModeFiles}
							<span class="text-muted-foreground text-xs">{repoModeFiles.length} of {listing?.files.length} files match</span>
						{/if}
					</div>
				</Tabs.Content>

				<Tabs.Content value="select" class="mt-3 space-y-2">
					{#if !key}
						<p class="text-muted-foreground text-sm">Enter a repository to list its files.</p>
					{:else if listing_loading}
						<p class="text-muted-foreground flex items-center gap-2 text-sm">
							<LoaderCircle class="size-4 animate-spin" /> Listing files…
						</p>
					{:else if listingFresh && listing}
						<div class="flex flex-wrap items-center gap-2">
							<Input bind:value={filter} placeholder="Filter: *Q4_K_M* or substring" class="h-8 max-w-xs font-mono" />
							<Button type="button" variant="ghost" size="sm" onclick={() => toggleAll(true)}>Select shown</Button>
							<Button type="button" variant="ghost" size="sm" onclick={() => toggleAll(false)}>Clear shown</Button>
							<span class="text-muted-foreground ml-auto text-xs">
								{selected.size} selected · {visibleFiles.length}/{listing.files.length} shown ·
								<span class="font-mono">{listing.sha.slice(0, 10)}</span>
							</span>
						</div>
						<div class="max-h-80 overflow-auto rounded-lg border">
							<table class="w-full text-sm">
								<thead class="bg-muted/60 sticky top-0 backdrop-blur">
									<tr class="text-muted-foreground text-left text-xs">
										<th class="w-9 px-3 py-2">
											<Checkbox
												checked={allVisibleSelected}
												indeterminate={someVisibleSelected}
												onCheckedChange={(v) => toggleAll(!!v)}
												aria-label="Select all shown"
											/>
										</th>
										<th class="py-2 font-medium">File</th>
										<th class="px-3 py-2 text-right font-medium">Size</th>
									</tr>
								</thead>
								<tbody>
									{#each visibleFiles.slice(0, MAX_ROWS) as f (f.path)}
										<tr
											class="hover:bg-muted/50 cursor-pointer border-t"
											onclick={() => (selected.has(f.path) ? selected.delete(f.path) : selected.add(f.path))}
										>
											<td class="px-3 py-1.5">
												<Checkbox checked={selected.has(f.path)} tabindex={-1} class="pointer-events-none" />
											</td>
											<td class="py-1.5 font-mono text-xs break-all">{f.path}</td>
											<td class="text-muted-foreground px-3 py-1.5 text-right text-xs whitespace-nowrap tabular-nums">
												{bytes(f.size)}
											</td>
										</tr>
									{/each}
								</tbody>
							</table>
							{#if visibleFiles.length > MAX_ROWS}
								<p class="text-muted-foreground border-t p-2 text-center text-xs">
									Showing first {MAX_ROWS} of {visibleFiles.length} — narrow the filter to see more.
								</p>
							{/if}
						</div>
					{/if}
				</Tabs.Content>

				<Tabs.Content value="file" class="mt-3 space-y-1.5">
					<Label for="path">File path</Label>
					<Input id="path" bind:value={singlePath} placeholder="model-Q4_K_M.gguf" class="font-mono" spellcheck={false} />
					<p class="text-muted-foreground text-xs">Tip: paste a /blob/… or /resolve/… URL into Repository to fill this in.</p>
				</Tabs.Content>
			</Tabs.Root>

			{#if listingError}
				<p class="text-destructive text-sm">{listingError}</p>
			{/if}

			{#each warnings as w (w)}
				<div
					class="border-warning/40 bg-warning/10 text-foreground flex items-start gap-2 rounded-lg border px-3 py-2 text-sm"
				>
					<TriangleAlert class="text-warning mt-0.5 size-4 shrink-0" />
					<span>{w}</span>
				</div>
			{/each}

			<div class="flex flex-wrap items-center justify-between gap-3 border-t pt-4">
				<div class="text-sm">
					{#if estimate}
						<span class="font-semibold tabular-nums">{bytes(estimate.bytes)}</span>
						<span class="text-muted-foreground">
							· {estimate.files} file{estimate.files === 1 ? '' : 's'}
							{#if estimate.unknown}· {estimate.unknown} of unknown size{/if}
						</span>
					{:else}
						<span class="text-muted-foreground">Size unknown until files are listed</span>
					{/if}
				</div>
				<Button type="submit" disabled={!canSubmit}>
					{#if submitting}<LoaderCircle class="size-4 animate-spin" />{:else}<Download class="size-4" />{/if}
					Download to cache
				</Button>
			</div>
		</form>
	</Card.Content>
</Card.Root>
