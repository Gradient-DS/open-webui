import { WEBUI_API_BASE_URL } from '$lib/constants';

export type CloudProvider = string;
export type ScheduleKind = 'content' | 'acl_refresh';
export type ScheduleAction = 'run' | 'retry_failed' | 'cancel' | 'suspend' | 'resume';

export interface Connection {
	id: string;
	source_kind: string;
	provider_identity?: string | null;
	provider_tenant_id?: string | null;
	lifecycle: string;
	last_error?: string | null;
}

export interface Authorization {
	authorize_url: string;
	expires_at?: string;
}

export interface ScheduleForm {
	connection_id: string;
	kind: ScheduleKind;
	scope: Record<string, string | boolean | null>;
	cadence_minutes?: number;
	label?: string | null;
	path?: string | null;
}

export type RunOutcome = 'succeeded' | 'partial' | 'failed' | 'cancelled';

// soev-api serialises StoredRun verbatim: a live run has `outcome: null` and no
// `finished_at`. There is no `status` field — derive one with `runStatus()`.
export interface SyncRun {
	id: string;
	started_at: string;
	finished_at?: string | null;
	outcome?: RunOutcome | null;
	error_code?: string | null;
	cancel_requested_at?: string | null;
	counts?: Record<string, number>;
	[key: string]: unknown;
}

export interface Schedule extends ScheduleForm {
	subscribers: string[];
	subscriber_count: number;
	document_count?: number;
	last_error?: string | null;
	id: string;
	source_kind: string;
	lifecycle: string;
	last_run?: SyncRun | null;
	next_due_at?: string | null;
	provider_secret_days_to_expiry?: number | null;
	connection: Connection;
}

export class CloudSyncError extends Error {
	constructor(
		public status: number,
		public code: string,
		message: string,
		public constraint?: string
	) {
		super(message);
		this.name = 'CloudSyncError';
	}
}

async function request<T>(token: string, path: string, method = 'GET', body?: unknown): Promise<T> {
	const response = await fetch(`${WEBUI_API_BASE_URL}/cloud-sync${path}`, {
		method,
		headers: {
			Authorization: `Bearer ${token}`,
			...(body === undefined ? {} : { 'Content-Type': 'application/json' })
		},
		...(body === undefined ? {} : { body: JSON.stringify(body) })
	});
	if (!response.ok) {
		const problem = await response.json().catch(() => null);
		const detail = typeof problem?.detail === 'object' ? problem.detail : problem;
		throw new CloudSyncError(
			response.status,
			typeof detail?.code === 'string' ? detail.code : 'request_failed',
			typeof detail?.detail === 'string' ? detail.detail : `HTTP ${response.status}`,
			typeof detail?.constraint === 'string' ? detail.constraint : undefined
		);
	}
	return response.status === 204 ? (undefined as T) : response.json();
}

const connectionPath = (id: string) => `/connections/${encodeURIComponent(id)}`;
const knowledgePath = (id: string) => `/knowledge/${encodeURIComponent(id)}`;
const schedulePath = (knowledgeId: string, id: string) =>
	`${knowledgePath(knowledgeId)}/schedules/${encodeURIComponent(id)}`;

// [Gradient] No authorize_url: the user already holds a healthy connection of this provider,
// which soev-api returns instead of creating another one. A personal MCP server (`mcp`) names
// its server: the user holds one connection per server.
export const createConnection = (token: string, provider: CloudProvider, serverId?: string) =>
	request<
		Omit<Authorization, 'authorize_url'> & { connection_id: string; authorize_url: string | null }
	>(
		token,
		'/connections',
		'POST',
		serverId === undefined ? { provider } : { provider, server_id: serverId }
	);

/** [Gradient] A personal MCP server: each person signs in to it with their own account. */
export interface McpServer {
	/** The server, as the External connections picker names it. */
	id: string;
	name: string;
	sign_in: 'connected' | 'required';
	/** The person's own connection: present while signed in and while a sign-in is needed again. */
	connection_id: string | null;
}
export const listMcpServers = async (token: string) =>
	(await request<{ servers: McpServer[] }>(token, '/mcp-servers')).servers;
export const listConnections = (token: string) => request<Connection[]>(token, '/connections');
export const getConnection = (token: string, id: string) =>
	request<Connection>(token, connectionPath(id));
export const getConnectionUsage = (token: string, id: string) =>
	request<{ knowledge_ids: string[] }>(token, `${connectionPath(id)}/usage`);
export const authorizeConnection = (token: string, id: string, silent = false) =>
	request<Authorization>(
		token,
		`${connectionPath(id)}/authorize`,
		'POST',
		silent ? { silent: true } : undefined
	);
export const revokeConnection = (token: string, id: string) =>
	request<void>(token, connectionPath(id), 'DELETE');
// [Gradient] Live search on for what the Microsoft login connected; the families turned on now.
export const grantAutoConnected = (token: string) =>
	request<{ families: string[] }>(token, '/live/auto', 'POST');
export const createSchedule = (token: string, knowledgeId: string, form: ScheduleForm) =>
	request<Schedule>(token, `${knowledgePath(knowledgeId)}/schedules`, 'POST', form);
export const deleteSchedule = (token: string, knowledgeId: string, id: string) =>
	request<void>(token, schedulePath(knowledgeId, id), 'DELETE');
export const getSyncStatus = (token: string, knowledgeId: string) =>
	request<{ schedules: Schedule[] }>(token, `${knowledgePath(knowledgeId)}/sync`);
export interface KnowledgeRun {
	schedule_id: string;
	job_id: string | null;
	code: string | null;
}
// One call runs every content schedule the user owns in this knowledge base;
// each keeps its own cooldown and refusals come back per schedule.
export const syncKnowledge = (token: string, knowledgeId: string) =>
	request<{ data: KnowledgeRun[] }>(token, `${knowledgePath(knowledgeId)}/sync`, 'POST');
export const runSchedule = (token: string, knowledgeId: string, id: string) =>
	request<{ job_id: string }>(token, `${schedulePath(knowledgeId, id)}/run`, 'POST');
// A run that lists the whole folder, so every file without a landed version is fetched again.
export const retryFailedSchedule = (token: string, knowledgeId: string, id: string) =>
	request<{ job_id: string }>(token, `${schedulePath(knowledgeId, id)}/retry_failed`, 'POST');
export const cancelSchedule = (token: string, knowledgeId: string, id: string) =>
	request<void>(token, `${schedulePath(knowledgeId, id)}/cancel`, 'POST');
export const suspendSchedule = (token: string, knowledgeId: string, id: string) =>
	request<void>(token, `${schedulePath(knowledgeId, id)}/suspend`, 'POST');
export const resumeSchedule = (token: string, knowledgeId: string, id: string) =>
	request<void>(token, `${schedulePath(knowledgeId, id)}/resume`, 'POST');

export interface SkippedItem {
	source_id: string;
	name?: string;
	code: string;
	// The fixed code soev-sync stored for the failure; absent on older platforms.
	reason?: string | null;
}

export const getSkippedItems = (token: string, knowledgeId: string, id: string) =>
	request<SkippedItem[]>(token, `${schedulePath(knowledgeId, id)}/skipped`);

export interface SyncPolicy {
	providers_enabled: string[];
	scope_shapes_allowed: Record<string, string[]>;
	min_cadence_minutes: number | null;
	default_cadence_minutes: number | null;
}

export const getPolicy = (token: string): Promise<SyncPolicy> =>
	request<SyncPolicy>(token, '/policy');

export interface LiveGrant {
	id: string;
	lifecycle: string;
	families: string[];
}
export const listLiveGrants = (
	token: string,
	id: string,
	family: 'live_documents' | 'mail' = 'live_documents'
) => request<LiveGrant[]>(token, `${connectionPath(id)}/live/${family}`);
export const enableLiveFamily = (
	token: string,
	id: string,
	family: 'live_documents' | 'mail' = 'live_documents'
) => request<LiveGrant>(token, `${connectionPath(id)}/live/${family}`, 'POST');

export interface SharedMailbox {
	address: string;
	added_at: string;
}
export interface MailboxList {
	enabled: boolean;
	consented: boolean;
	mailboxes: SharedMailbox[];
}
export const listMailboxes = (token: string, id: string) =>
	request<MailboxList>(token, `${connectionPath(id)}/mailboxes`);
export const addMailbox = (token: string, id: string, address: string) =>
	request<SharedMailbox>(token, `${connectionPath(id)}/mailboxes`, 'POST', { address });
export const removeMailbox = (token: string, id: string, address: string) =>
	request<void>(token, `${connectionPath(id)}/mailboxes/${encodeURIComponent(address)}`, 'DELETE');
