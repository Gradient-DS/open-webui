<script lang="ts">
	// [Gradient] Meetings lights up in the sidebar, a recording runs with a live transcript, then the summary.
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as i18nType } from 'i18next';

	import Mic from '$lib/components/icons/Mic.svelte';
	import PencilSquare from '$lib/components/icons/PencilSquare.svelte';
	import Search from '$lib/components/icons/Search.svelte';

	const i18n = getContext<Writable<i18nType>>('i18n');

	const lines = [
		{ who: 'Sanne', text: 'Then we set the handover for 20 January.' },
		{ who: 'Joris', text: 'I will request the quote by Friday.' },
		{ who: 'Sanne', text: 'Fine, and I will plan the inspection.' }
	];
</script>

<div class="flex gap-2.5 w-full max-w-sm h-48">
	<div
		class="w-28 shrink-0 rounded-2xl border border-gray-100 dark:border-gray-800 bg-white dark:bg-gray-850 shadow-lg p-1.5 flex flex-col gap-1 text-xs whitespace-nowrap"
	>
		<div class="flex items-center gap-1.5 px-1.5 py-1 text-gray-600 dark:text-gray-300">
			<PencilSquare className="size-3" strokeWidth="2" />
			{$i18n.t('New Chat')}
		</div>
		<div
			class="entry flex items-center gap-1.5 px-1.5 py-1 rounded-lg text-gray-600 dark:text-gray-300"
		>
			<Mic className="size-3" strokeWidth="2" />
			{$i18n.t('Meetings')}
		</div>
		<div class="flex items-center gap-1.5 px-1.5 py-1 text-gray-600 dark:text-gray-300">
			<Search className="size-3" strokeWidth="2" />
			{$i18n.t('Search')}
		</div>
		<div class="line mx-1.5 mt-1.5 w-3/4"></div>
		<div class="line faint mx-1.5 w-1/2"></div>
	</div>

	<div
		class="relative flex-1 min-w-0 overflow-hidden rounded-2xl border border-gray-100 dark:border-gray-800 bg-white dark:bg-gray-850 shadow-lg p-2.5 flex flex-col gap-1.5"
	>
		<span
			class="rec self-start inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[0.6875rem] font-semibold text-red-600 bg-red-100 dark:text-red-300 dark:bg-red-400/15"
		>
			<i class="dot size-1.5 rounded-full bg-red-600"></i>
			12:04
			<span class="flex items-center gap-0.5 h-3">
				{#each [0, 1, 2, 3] as i}
					<b class="bar w-0.5 rounded-sm bg-red-600" style="animation-delay: {i * 0.15}s"></b>
				{/each}
			</span>
		</span>
		{#each lines as line, i}
			<div class="said flex gap-1.5 items-baseline text-[0.6875rem]" style="--d: {1.4 + i * 0.6}s">
				<span class="font-semibold text-sky-600 dark:text-sky-400">{line.who}</span>
				<span class="text-gray-700 dark:text-gray-200">{$i18n.t(line.text)}</span>
			</div>
		{/each}
		<div
			class="summary absolute inset-2.5 rounded-xl border border-gray-100 dark:border-gray-800 bg-white dark:bg-gray-850 p-2.5 flex flex-col gap-1.5"
		>
			<div class="text-xs font-semibold text-gray-800 dark:text-gray-100">{$i18n.t('Summary')}</div>
			<div class="line w-11/12"></div>
			<div class="line faint w-2/3"></div>
			<div class="mt-1 text-xs font-semibold text-gray-800 dark:text-gray-100">
				{$i18n.t('Action items')}
			</div>
			{#each [{ text: 'Request the quote', owner: 'Joris · 9 jan' }, { text: 'Plan the inspection', owner: 'Sanne · 13 jan' }] as item}
				<div class="flex items-center gap-1.5 text-[0.6875rem] text-gray-600 dark:text-gray-300">
					<span class="size-2.5 shrink-0 rounded-[3px] border-[1.5px] border-green-600"></span>
					{$i18n.t(item.text)}
					<span class="ml-auto text-[0.625rem] text-gray-400 whitespace-nowrap">{item.owner}</span>
				</div>
			{/each}
		</div>
	</div>
</div>

<style>
	.line {
		height: 0.35rem;
		border-radius: 9999px;
		background: rgb(148 163 184 / 0.45);
	}
	.faint {
		background: rgb(148 163 184 / 0.25);
	}
	.entry {
		animation: entry 8s ease-out infinite;
	}
	.rec {
		opacity: 0;
		animation: rec 8s ease-out infinite;
	}
	.dot {
		animation: blink 1s infinite;
	}
	.bar {
		height: 3px;
		animation: bar 0.9s ease-in-out infinite;
	}
	.said {
		opacity: 0;
		animation: said 8s ease-out infinite;
		animation-delay: var(--d);
	}
	.summary {
		opacity: 0;
		animation: summary 8s ease-out infinite;
	}
	@keyframes entry {
		0%,
		4% {
			background: transparent;
		}
		8%,
		100% {
			background: rgb(14 165 233 / 0.12);
			color: rgb(2 132 199);
		}
	}
	@keyframes rec {
		0%,
		12% {
			opacity: 0;
		}
		16%,
		55% {
			opacity: 1;
		}
		60%,
		100% {
			opacity: 0;
		}
	}
	@keyframes blink {
		50% {
			opacity: 0.2;
		}
	}
	@keyframes bar {
		50% {
			height: 12px;
		}
	}
	@keyframes said {
		0% {
			opacity: 0;
			transform: translateY(5px);
		}
		6%,
		52% {
			opacity: 1;
			transform: none;
		}
		58%,
		100% {
			opacity: 0;
		}
	}
	@keyframes summary {
		0%,
		58% {
			opacity: 0;
			transform: translateY(8px);
		}
		64%,
		94% {
			opacity: 1;
			transform: none;
		}
		100% {
			opacity: 0;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.entry,
		.rec,
		.dot,
		.bar,
		.said {
			animation: none;
			opacity: 1;
		}
		.summary {
			display: none;
		}
	}
</style>
