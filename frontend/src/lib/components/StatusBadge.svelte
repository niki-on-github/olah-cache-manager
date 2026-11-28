<script lang="ts">
	import CircleCheck from '@lucide/svelte/icons/circle-check'
	import CircleX from '@lucide/svelte/icons/circle-x'
	import CircleDashed from '@lucide/svelte/icons/circle-dashed'
	import CirclePause from '@lucide/svelte/icons/circle-pause'
	import CircleAlert from '@lucide/svelte/icons/circle-alert'
	import Ban from '@lucide/svelte/icons/ban'
	import LoaderCircle from '@lucide/svelte/icons/loader-circle'
	import RotateCw from '@lucide/svelte/icons/rotate-cw'
	import Search from '@lucide/svelte/icons/search'
	import Clock from '@lucide/svelte/icons/clock'
	import type { FileStatus, JobStatus } from '$lib/api'
	import { cn } from '$lib/utils'

	let { status, compact = false }: { status: JobStatus | FileStatus; compact?: boolean } = $props()

	const styles: Record<string, { label: string; cls: string; icon: typeof CircleCheck; spin?: boolean }> = {
		queued: { label: 'Queued', cls: 'text-muted-foreground bg-muted', icon: Clock },
		pending: { label: 'Pending', cls: 'text-muted-foreground bg-muted', icon: CircleDashed },
		resolving: { label: 'Resolving', cls: 'text-info bg-info/10', icon: Search },
		running: { label: 'Downloading', cls: 'text-info bg-info/10', icon: LoaderCircle, spin: true },
		downloading: { label: 'Downloading', cls: 'text-info bg-info/10', icon: LoaderCircle, spin: true },
		retrying: { label: 'Retrying', cls: 'text-warning bg-warning/10', icon: RotateCw },
		paused: { label: 'Paused', cls: 'text-warning bg-warning/10', icon: CirclePause },
		done: { label: 'Done', cls: 'text-success bg-success/10', icon: CircleCheck },
		partial: { label: 'Partial', cls: 'text-warning bg-warning/10', icon: CircleAlert },
		failed: { label: 'Failed', cls: 'text-destructive bg-destructive/10', icon: CircleX },
		cancelled: { label: 'Cancelled', cls: 'text-muted-foreground bg-muted', icon: Ban },
	}
	const s = $derived(styles[status] ?? styles.pending)
	const Icon = $derived(s.icon)
</script>

<span
	class={cn(
		'inline-flex shrink-0 items-center gap-1 rounded-full font-medium whitespace-nowrap',
		compact ? 'p-0.5' : 'px-2 py-0.5 text-xs',
		s.cls,
	)}
	title={s.label}
>
	<Icon class={cn('size-3.5', s.spin && 'animate-spin')} />
	{#if !compact}{s.label}{/if}
</span>
