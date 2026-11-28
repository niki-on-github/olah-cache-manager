<script lang="ts">
	import type { Snippet } from 'svelte'

	let { label, value, hint, children }: { label: string; value: string; hint?: string; children?: Snippet } =
		$props()
</script>

<div class="bg-card rounded-xl border p-4">
	<div class="text-muted-foreground text-xs font-medium tracking-wide uppercase">{label}</div>
	<div class="mt-1 text-2xl font-semibold tabular-nums">{value}</div>
	{#if hint}<div class="text-muted-foreground mt-0.5 truncate text-xs">{hint}</div>{/if}
	{#if children}<div class="mt-2">{@render children()}</div>{/if}
</div>
