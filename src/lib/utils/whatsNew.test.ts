import { describe, expect, it } from 'vitest';

import {
	CURRENT_RELEASE,
	RELEASES,
	TOURS,
	currentTour,
	newModels,
	retiredModels,
	shouldShowWhatsNew,
	whatsNewSlides,
	type Release
} from './whatsNew';

const user = (features: Record<string, boolean> = {}) => ({
	role: 'user',
	permissions: { features }
});

const release: Release = {
	version: '9.9',
	notesUrl: 'https://docs.example/notes',
	slides: ['auto_mode', 'citations', 'models', 'outlook', 'onedrive'],
	models: [{ match: /model-a/, description: 'A for everything' }]
};

const slides = (
	features: Record<string, unknown>,
	u: ReturnType<typeof user> | { role: string },
	models: { name: string }[] = []
) => whatsNewSlides(release, { features, user: u, models });

describe('whatsNewSlides', () => {
	it('shows only citations when the tenant has none of the gated features', () => {
		expect(slides({}, user())).toEqual(['citations']);
	});

	it('shows every slide for a tenant with all features', () => {
		const features = {
			enable_web_search: true,
			enable_document_writer: true,
			enable_live_mail: true,
			enable_live_documents: true
		};
		expect(slides(features, user({ web_search: true }), [{ name: 'Model A' }])).toEqual([
			'auto_mode',
			'citations',
			'models',
			'outlook',
			'onedrive'
		]);
	});

	it('skips auto mode when the user may not use either tool', () => {
		expect(slides({ enable_web_search: true, enable_document_writer: true }, user())).toEqual([
			'citations'
		]);
	});

	it('lets admins bypass tool permissions', () => {
		expect(slides({ enable_web_search: true }, { role: 'admin' })).toContain('auto_mode');
	});

	it('skips auto mode when the document writer tier flag is off', () => {
		const features = { enable_document_writer: true, feature_document_writer: false };
		expect(slides(features, user({ document_writer: true }))).toEqual(['citations']);
	});

	it('shows Outlook without OneDrive', () => {
		expect(slides({ enable_live_mail: true }, user())).toEqual(['citations', 'outlook']);
	});

	it('keeps the order and choice of the release', () => {
		const only = { ...release, slides: ['onedrive', 'citations'] as Release['slides'] };
		const features = { enable_live_documents: true, enable_live_mail: true };
		expect(whatsNewSlides(only, { features, user: user(), models: [] })).toEqual([
			'onedrive',
			'citations'
		]);
	});
});

describe('newModels', () => {
	it('tells GLM-5.3 and its Flash variant apart, by their ids', () => {
		const names = newModels(RELEASES[0], [
			{ id: 'zai-org/glm-5.3' },
			{ id: 'zai-org/glm-5.3-flash' }
		]).map((model) => model.name);
		expect(names).toEqual(['zai-org/glm-5.3', 'zai-org/glm-5.3-flash']);
	});

	it('ignores hidden models, assistants and older models', () => {
		const models = [
			{ id: 'mistral-large-4', info: { meta: { hidden: true } } },
			{ id: 'my-assistant-glm-5.3', info: { base_model_id: 'zai-org/glm-5.3' } },
			{ id: 'zai-org/glm-5.2-fp8' },
			{ id: 'google/gemma-4-31b-it' }
		];
		expect(newModels(RELEASES[0], models)).toEqual([]);
	});

	it("uses the tenant's list for this release, in its order", () => {
		const models = [
			{ id: 'model-a', name: 'Model A (EU)' },
			{ id: 'vendor/model-b', name: 'Model B' },
			{ id: 'vendor/model-c', name: 'Model C' }
		];
		const configured = { '9.9': ['vendor/model-b', 'model-a', 'vendor/not-in-picker'] };
		expect(newModels(release, models, configured)).toEqual([
			{ name: 'vendor/model-b', description: undefined },
			{ name: 'model-a', description: 'A for everything' }
		]);
	});

	it('announces none when the tenant lists none', () => {
		expect(newModels(release, [{ id: 'model-a' }], { '9.9': [] })).toEqual([]);
	});

	it("ignores a tenant's list for another release", () => {
		expect(newModels(release, [{ id: 'model-a' }], { '9.8': [] })).toEqual([
			{ name: 'model-a', description: 'A for everything' }
		]);
	});
});

describe('shouldShowWhatsNew', () => {
	it('shows once per minor release', () => {
		expect(shouldShowWhatsNew(undefined, user(), release)).toBe(true);
		expect(shouldShowWhatsNew('9.8', user(), release)).toBe(true);
		expect(shouldShowWhatsNew('9.9', user(), release)).toBe(false);
	});

	it('announces the last release in the registry', () => {
		expect(CURRENT_RELEASE).toBe(RELEASES[RELEASES.length - 1]);
		expect(CURRENT_RELEASE.version).toMatch(/^\d+\.\d+$/);
	});

	it('never shows to pending users', () => {
		expect(shouldShowWhatsNew(undefined, { role: 'pending' }, release)).toBe(false);
	});
});

const tour: Release = {
	version: 'update-1',
	slides: ['models', 'meetings', 'workspace', 'dictation'],
	models: []
};

const tourSlides = (
	features: Record<string, unknown>,
	u: Parameters<typeof whatsNewSlides>[1]['user'],
	retired: { name: string; replacedBy?: string }[] = []
) => whatsNewSlides(tour, { features, user: u, models: [], retired });

describe('update tours', () => {
	it("shows the tenant's update tour instead of the release's", () => {
		expect(currentTour({ whats_new_tour: TOURS[0].version })).toBe(TOURS[0]);
	});

	it("falls back to the release's tour when the tenant names none or an unknown one", () => {
		expect(currentTour({})).toBe(CURRENT_RELEASE);
		expect(currentTour({ whats_new_tour: 'no-such-tour' })).toBe(CURRENT_RELEASE);
		expect(currentTour(undefined)).toBe(CURRENT_RELEASE);
	});

	it('gives every update tour an id no release uses', () => {
		const releases = new Set(RELEASES.map((release) => release.version));
		expect(TOURS.filter((t) => releases.has(t.version))).toEqual([]);
	});

	it('shows an update tour once, also to users who saw the release', () => {
		expect(shouldShowWhatsNew(CURRENT_RELEASE.version, user(), tour)).toBe(true);
		expect(shouldShowWhatsNew('update-1', user(), tour)).toBe(false);
	});

	it('shows meetings only when the tenant has them and the user may use them', () => {
		expect(
			tourSlides({ feature_meetings: true, feature_voice: false }, user({ meetings: true }))
		).toEqual(['meetings']);
		expect(tourSlides({ feature_meetings: true, feature_voice: false }, user())).toEqual([]);
		expect(tourSlides({ feature_voice: false }, user({ meetings: true }))).toEqual([]);
	});

	it('shows the workspace only with the tenant switch, the tier flag and the permission', () => {
		const on = { enable_workspace: true, feature_voice: false };
		expect(tourSlides(on, user({ workspace: true }))).toEqual(['workspace']);
		expect(tourSlides({ ...on, feature_workspace: false }, user({ workspace: true }))).toEqual([]);
		expect(tourSlides(on, user())).toEqual([]);
		expect(tourSlides(on, { role: 'admin' })).toEqual(['workspace']);
	});

	it('shows dictation unless voice is off or the user may not dictate', () => {
		expect(tourSlides({}, user())).toEqual(['dictation']);
		expect(tourSlides({ feature_voice: false }, user())).toEqual([]);
		expect(tourSlides({}, { role: 'user', permissions: { chat: { stt: false } } })).toEqual([]);
	});

	it('shows the models slide for retired models alone', () => {
		expect(tourSlides({ feature_voice: false }, user(), [{ name: 'vendor/old' }])).toEqual([
			'models'
		]);
	});
});

describe('retiredModels', () => {
	it("lists the tenant's retired models for this tour, with their replacement", () => {
		const configured = {
			'update-1': { 'vendor/old': 'vendor/new', 'vendor/gone': '' },
			'9.9': { x: '' }
		};
		expect(retiredModels(tour, configured)).toEqual([
			{ name: 'vendor/old', replacedBy: 'vendor/new' },
			{ name: 'vendor/gone' }
		]);
	});

	it('lists none without a configuration for this tour', () => {
		expect(retiredModels(tour, undefined)).toEqual([]);
		expect(retiredModels(tour, { '9.9': { x: '' } })).toEqual([]);
	});
});
