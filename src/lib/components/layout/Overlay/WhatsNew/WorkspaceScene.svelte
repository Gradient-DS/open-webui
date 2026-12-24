<script lang="ts">
	// [Gradient] How to turn the Workspace on: the + menu opens at "Attach tools", the Workspace switch flips on, its
	// button turns blue in the bar, and the answer brings back a real file to download.
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as i18nType } from 'i18next';

	import ArrowDownTray from '$lib/components/icons/ArrowDownTray.svelte';
	import CommandLine from '$lib/components/icons/CommandLine.svelte';
	import Document from '$lib/components/icons/Document.svelte';
	import GlobeAlt from '$lib/components/icons/GlobeAlt.svelte';
	import Pin from '$lib/components/icons/Pin.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';

	const i18n = getContext<Writable<i18nType>>('i18n');
</script>

<div class="relative flex flex-col justify-end w-full max-w-sm h-52">
	<div
		class="file absolute left-0 top-1 flex items-center gap-2.5 rounded-2xl border border-gray-100 dark:border-gray-800 bg-white dark:bg-gray-850 shadow-lg px-2.5 py-2"
	>
		<span
			class="size-8 rounded-lg inline-flex items-center justify-center bg-gray-100 dark:bg-gray-800 text-gray-400"
		>
			<Document className="size-4" strokeWidth="1.75" />
		</span>
		<div>
			<div class="text-xs font-medium text-gray-800 dark:text-gray-100">
				{$i18n.t('quotes_q4.xlsx')}
			</div>
			<div class="text-[0.625rem] text-gray-400">XLSX</div>
		</div>
		<span
			class="ml-2 inline-flex items-center gap-1 rounded-full bg-gray-100 dark:bg-gray-800 px-2 py-0.5 text-[0.6875rem] font-medium text-gray-700 dark:text-gray-200"
		>
			<ArrowDownTray className="size-3" strokeWidth="2" />
			{$i18n.t('Download')}
		</span>
	</div>

	<div
		class="menu absolute left-0 bottom-12 w-56 rounded-2xl border border-gray-100 dark:border-gray-800 bg-white dark:bg-gray-850 shadow-lg p-1.5"
	>
		<div
			class="px-2 pt-1 pb-0.5 text-[0.5625rem] font-semibold tracking-wider uppercase text-gray-400"
		>
			{$i18n.t('Attach tools')}
		</div>
		{#each [{ label: 'Search the web', on: true }, { label: 'Document writer', on: false }] as row}
			<div
				class="flex items-center gap-2 rounded-lg px-2 py-1 text-xs text-gray-800 dark:text-gray-100"
			>
				{#if row.on}
					<GlobeAlt className="size-3.5" strokeWidth="1.75" />
				{:else}
					<Document className="size-3.5" strokeWidth="1.75" />
				{/if}
				{$i18n.t(row.label)}
				<span class="switch ml-auto" class:on={row.on}></span>
				<Pin className="size-3 text-gray-300 dark:text-gray-600" />
			</div>
		{/each}
		<div
			class="ws flex items-center gap-2 rounded-lg px-2 py-1 text-xs text-gray-800 dark:text-gray-100"
		>
			<CommandLine className="size-3.5" strokeWidth="1.75" />
			{$i18n.t('Workspace')}
			<span class="switch flip ml-auto"></span>
			<Pin className="size-3 text-gray-300 dark:text-gray-600" />
		</div>
	</div>

	<div
		class="flex items-center gap-2 rounded-3xl border border-gray-100 dark:border-gray-800 bg-white dark:bg-gray-850 shadow-md px-2.5 py-2"
	>
		<span
			class="plus size-6 shrink-0 rounded-full inline-flex items-center justify-center bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-300"
		>
			<Plus className="size-3.5" strokeWidth="2" />
		</span>
		<span
			class="size-6 shrink-0 rounded-full inline-flex items-center justify-center text-sky-600 bg-sky-100 dark:text-sky-300 dark:bg-sky-400/15"
		>
			<GlobeAlt className="size-3.5" strokeWidth="1.75" />
		</span>
		<span
			class="wsbtn size-6 shrink-0 rounded-full inline-flex items-center justify-center text-sky-600 bg-sky-100 dark:text-sky-300 dark:bg-sky-400/15"
		>
			<CommandLine className="size-3.5" strokeWidth="1.75" />
		</span>
		<span class="typed overflow-hidden whitespace-nowrap text-xs text-gray-800 dark:text-gray-100">
			{$i18n.t('Make an Excel of the quotes')}
		</span>
		<span class="flex-1"></span>
		<span
			class="size-6 shrink-0 rounded-full inline-flex items-center justify-center bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-300"
		>
			<svg
				class="size-3.5"
				viewBox="0 0 24 24"
				fill="none"
				stroke="currentColor"
				stroke-width="2.25"
				stroke-linecap="round"
				stroke-linejoin="round"
				aria-hidden="true"><path d="M12 19V5m-6 6 6-6 6 6" /></svg
			>
		</span>
	</div>
</div>

<style>
	.switch {
		position: relative;
		width: 1.625rem;
		height: 0.9375rem;
		flex-shrink: 0;
		border-radius: 9999px;
		background: rgb(209 213 219);
	}
	.switch::after {
		content: '';
		position: absolute;
		top: 2px;
		left: 2px;
		width: 0.6875rem;
		height: 0.6875rem;
		border-radius: 9999px;
		background: white;
	}
	.switch.on {
		background: rgb(17 24 39);
	}
	.switch.on::after {
		transform: translateX(0.6875rem);
	}
	:global(.dark) .switch.on {
		background: white;
	}
	:global(.dark) .switch.on::after {
		background: rgb(17 24 39);
	}
	.flip {
		animation: switch 9s ease-out infinite;
	}
	.flip::after {
		animation: knob 9s ease-out infinite;
	}
	:global(.dark) .flip {
		animation-name: switch-dark;
	}
	:global(.dark) .flip::after {
		animation-name: knob-dark;
	}
	.plus {
		animation: press 9s ease-out infinite;
	}
	.menu {
		opacity: 0;
		transform-origin: bottom left;
		animation: menu 9s cubic-bezier(0.2, 0.8, 0.2, 1) infinite;
	}
	.ws {
		animation: row 9s ease-out infinite;
	}
	.wsbtn {
		opacity: 0;
		animation: button 9s ease-out infinite;
	}
	.typed {
		max-width: 0;
		animation: type 9s steps(30) infinite;
	}
	.file {
		opacity: 0;
		animation: file 9s ease-out infinite;
	}
	@keyframes press {
		0%,
		6%,
		13%,
		100% {
			transform: none;
			box-shadow: none;
		}
		9% {
			transform: scale(0.9);
			box-shadow: 0 0 0 4px rgb(14 165 233 / 0.25);
		}
	}
	@keyframes menu {
		0%,
		9% {
			opacity: 0;
			transform: scale(0.94) translateY(6px);
		}
		13%,
		40% {
			opacity: 1;
			transform: none;
		}
		45%,
		100% {
			opacity: 0;
			transform: scale(0.97);
		}
	}
	@keyframes row {
		0%,
		18%,
		44%,
		100% {
			background: transparent;
		}
		22%,
		40% {
			background: rgb(148 163 184 / 0.14);
		}
	}
	@keyframes switch {
		0%,
		24% {
			background: rgb(209 213 219);
		}
		28%,
		100% {
			background: rgb(17 24 39);
		}
	}
	@keyframes knob {
		0%,
		24% {
			transform: none;
		}
		28%,
		100% {
			transform: translateX(0.6875rem);
		}
	}
	@keyframes switch-dark {
		0%,
		24% {
			background: rgb(75 85 99);
		}
		28%,
		100% {
			background: white;
		}
	}
	@keyframes knob-dark {
		0%,
		24% {
			transform: none;
			background: white;
		}
		28%,
		100% {
			transform: translateX(0.6875rem);
			background: rgb(17 24 39);
		}
	}
	@keyframes button {
		0%,
		28% {
			opacity: 0;
			transform: scale(0.6);
		}
		33% {
			opacity: 1;
			transform: scale(1.12);
		}
		37%,
		94% {
			opacity: 1;
			transform: none;
		}
		100% {
			opacity: 0;
		}
	}
	@keyframes type {
		0%,
		46% {
			max-width: 0;
		}
		62%,
		94% {
			max-width: 12rem;
		}
		100% {
			max-width: 0;
		}
	}
	@keyframes file {
		0%,
		66% {
			opacity: 0;
			transform: translateY(10px);
		}
		72%,
		94% {
			opacity: 1;
			transform: none;
		}
		100% {
			opacity: 0;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.flip,
		.flip::after,
		.plus,
		.ws,
		.wsbtn,
		.file {
			animation: none;
			opacity: 1;
		}
		.menu {
			display: none;
		}
		.typed {
			animation: none;
			max-width: 12rem;
		}
	}
</style>
