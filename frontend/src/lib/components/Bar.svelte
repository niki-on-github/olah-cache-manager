<script lang="ts">
	import { cn } from '$lib/utils'

	let {
		value,
		tone = 'info',
		active = false,
		class: className = '',
	}: { value: number; tone?: 'info' | 'success' | 'warning' | 'destructive' | 'muted'; active?: boolean; class?: string } =
		$props()

	const color = $derived(
		{
			info: 'bg-info',
			success: 'bg-success',
			warning: 'bg-warning',
			destructive: 'bg-destructive',
			muted: 'bg-muted-foreground/40',
		}[tone],
	)
</script>

<div
	class={cn('bg-muted relative h-1.5 w-full overflow-hidden rounded-full', className)}
	role="progressbar"
	aria-valuemin={0}
	aria-valuemax={100}
	aria-valuenow={Math.round(value)}
>
	<div class={cn('h-full rounded-full transition-[width] duration-700 ease-out', color)} style="width: {value}%">
		{#if active}
			<div class="bar-shine h-full w-full"></div>
		{/if}
	</div>
</div>

<style>
	.bar-shine {
		background-image: linear-gradient(
			90deg,
			transparent 0%,
			color-mix(in oklch, white 35%, transparent) 50%,
			transparent 100%
		);
		background-size: 200% 100%;
		animation: shine 1.6s linear infinite;
	}
	@keyframes shine {
		from {
			background-position: 200% 0;
		}
		to {
			background-position: -200% 0;
		}
	}
</style>
