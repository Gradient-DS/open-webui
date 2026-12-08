<script lang="ts">
	// [Gradient] Vergadering: a large start card on the meetings page. Primary takes the meetings
	// accent; the illustration is decorative and takes the card's text colour.
	import ExclamationTriangle from '$lib/components/icons/ExclamationTriangle.svelte';
	import { ACCENT } from './styles';

	let {
		href,
		title,
		description,
		illustration,
		primary = false,
		hint = null
	}: {
		/** null renders the card greyed out, with `hint` saying why. */
		href: string | null;
		title: string;
		description: string;
		illustration: 'room' | 'online';
		primary?: boolean;
		hint?: string | null;
	} = $props();

	const base =
		'flex min-h-32 w-full flex-col rounded-2xl px-5 py-5 text-left transition outline-hidden focus-visible:ring-2 focus-visible:ring-gray-400 focus-visible:ring-offset-2 dark:focus-visible:ring-offset-gray-900';
	const look = $derived(
		primary
			? ACCENT
			: href
				? 'border border-gray-100 text-gray-900 hover:bg-gray-50 dark:border-gray-850 dark:text-gray-100 dark:hover:bg-gray-900'
				: 'border border-gray-100 text-gray-900 dark:border-gray-850 dark:text-gray-100'
	);
</script>

{#snippet body()}
	<!-- Title and illustration sit at the same height in every card; a warning goes below them.
	     A greyed-out card fades its content, never the warning that says why. -->
	<div class="flex items-center gap-4 {href ? '' : 'opacity-50'}">
		<div class="min-w-0 flex-1">
			<div class="text-base font-medium">{title}</div>
			<div class="mt-1 text-sm {primary ? 'opacity-80' : 'text-gray-500'}">{description}</div>
		</div>

		<svg
			class="h-16 w-24 shrink-0"
			viewBox="0 0 96 64"
			fill="currentColor"
			aria-hidden="true"
			focusable="false"
		>
			{#if illustration === 'room'}
				<rect
					x="38"
					y="2"
					width="22"
					height="10"
					rx="5"
					fill="none"
					stroke="currentColor"
					stroke-width="2"
				/>
				<circle cx="44" cy="7" r="1.3" />
				<circle cx="49" cy="7" r="1.3" />
				<circle cx="54" cy="7" r="1.3" />
				<circle cx="32" cy="26" r="8" opacity="0.9" />
				<path d="M16 62a16 16 0 0 1 32 0Z" opacity="0.9" />
				<circle cx="64" cy="26" r="8" opacity="0.55" />
				<path d="M48 62a16 16 0 0 1 32 0Z" opacity="0.55" />
			{:else}
				<rect
					x="14"
					y="6"
					width="68"
					height="44"
					rx="5"
					fill="none"
					stroke="currentColor"
					stroke-width="2.5"
				/>
				<rect x="20" y="12" width="26" height="32" rx="3" opacity="0.2" />
				<rect x="50" y="12" width="26" height="32" rx="3" opacity="0.2" />
				<circle cx="33" cy="24" r="4.5" opacity="0.85" />
				<path d="M25 40a8 8 0 0 1 16 0Z" opacity="0.85" />
				<circle cx="63" cy="24" r="4.5" opacity="0.5" />
				<path d="M55 40a8 8 0 0 1 16 0Z" opacity="0.5" />
				<rect x="4" y="56" width="88" height="3" rx="1.5" />
			{/if}
		</svg>
	</div>

	{#if hint}
		<div class="mt-3 flex items-start gap-1.5 text-xs font-medium text-gray-700 dark:text-gray-300">
			<ExclamationTriangle className="mt-px size-3.5 shrink-0" strokeWidth="2" />
			<span>{hint}</span>
		</div>
	{/if}
{/snippet}

{#if href}
	<a {href} class="{base} {look}">
		{@render body()}
	</a>
{:else}
	<div class="{base} {look} cursor-not-allowed" aria-disabled="true">
		{@render body()}
	</div>
{/if}
