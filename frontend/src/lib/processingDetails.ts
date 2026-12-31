import type { ProcessingDetails, ProcessingStep } from '../api/client';

const STAGES: Record<string, string> = {
  source: 'received.stage.source',
  sync: 'received.stage.sync',
  'imap.discover': 'received.stage.imap_discover',
  'imap.filter': 'received.stage.imap_filter',
  'imap.fetch': 'received.stage.imap_fetch',
  routing: 'received.stage.routing',
  forwarded: 'received.stage.forwarded',
  'attachment.pdf': 'received.stage.attachment_pdf',
  'parse.lodging': 'received.stage.parse_lodging',
  'parse.rental': 'received.stage.parse_rental',
  'parse.bcbp': 'received.stage.parse_bcbp',
  'parse.airline': 'received.stage.parse_airline',
  'parse.gds': 'received.stage.parse_gds',
  'parse.schema_org': 'received.stage.parse_schema_org',
  'parse.kitinerary': 'received.stage.parse_kitinerary',
  'parse.ai': 'received.stage.parse_ai',
  validation: 'received.stage.validation',
  flight: 'received.stage.flight',
  parse: 'received.stage.parse',
  dedup: 'received.stage.dedup',
  provider: 'received.stage.provider',
};

const STATUSES: Record<string, string> = {
  started: 'received.status.started',
  matched: 'received.status.matched',
  skipped: 'received.status.skipped',
  error: 'received.status.error',
  rejected: 'received.status.rejected',
  created: 'received.status.created',
  updated: 'received.status.updated',
  duplicate: 'received.status.duplicate',
  complete: 'received.status.complete',
};

const REASONS: Record<string, string> = {
  no_rule: 'received.reason.no_rule',
  no_match: 'received.reason.no_match',
  gate_disabled: 'received.reason.gate_disabled',
  extractor_unavailable: 'received.reason.extractor_unavailable',
  invalid_leg: 'received.reason.invalid_leg',
  no_existing_flight: 'received.reason.no_existing_flight',
  duplicate_email: 'received.reason.duplicate_email',
  routed_unknown: 'received.reason.routed_unknown',
  routed_rejected: 'received.reason.routed_rejected',
  older_message: 'received.reason.older_message',
  implausible: 'received.reason.implausible',
  not_forwarded: 'received.reason.not_forwarded',
  no_itinerary: 'received.reason.no_itinerary',
  forwarded_subject: 'received.reason.forwarded_subject',
  import_error: 'received.reason.import_error',
  already_processed: 'received.reason.already_processed',
  processing_error: 'received.reason.processing_error',
  launch_error: 'received.reason.launch_error',
  invalid_json: 'received.reason.invalid_json',
  extractor_exit: 'received.reason.extractor_exit',
  no_items: 'received.reason.no_items',
  timeout: 'received.reason.timeout',
  javascript_error: 'received.reason.javascript_error',
  provider_unreachable: 'received.reason.provider_unreachable',
  implausible_leg: 'received.reason.implausible_leg',
  no_pdf: 'received.reason.no_pdf',
  multiple_delivery_addresses: 'received.reason.multiple_delivery_addresses',
  address_match: 'received.reason.address_match',
  no_eligible_recipient: 'received.reason.no_eligible_recipient',
  missing_airport: 'received.reason.missing_airport',
  same_airport: 'received.reason.same_airport',
  missing_time: 'received.reason.missing_time',
  arrival_before_departure: 'received.reason.arrival_before_departure',
  duration_too_short: 'received.reason.duration_too_short',
  duration_too_long: 'received.reason.duration_too_long',
  implausible_speed: 'received.reason.implausible_speed',
  already_tried: 'received.reason.already_tried',
  flight_signal_required: 'received.reason.flight_signal_required',
  no_result: 'received.reason.no_result',
  ai_unavailable: 'received.reason.ai_unavailable',
};

export function processingStageKey(stage: string): string {
  return STAGES[stage] ?? 'received.stage.other';
}

export function processingStatusKey(status: string): string {
  return STATUSES[status] ?? 'received.status.other';
}

export function processingReasonKey(reason: string | null | undefined): string | null {
  return reason ? (REASONS[reason] ?? 'received.reason.other') : null;
}

export function safeProcessingDetails(value: ProcessingDetails | null | undefined): {
  durationMs: number;
  parserVersion: string;
  steps: ProcessingStep[];
} | null {
  if (!value || !Array.isArray(value.steps)) return null;
  return {
    durationMs:
      Number.isFinite(value.duration_ms) && value.duration_ms >= 0 ? Math.round(value.duration_ms) : 0,
    parserVersion: typeof value.parser_version === 'string' ? value.parser_version : '',
    steps: value.steps.filter(
      (step) =>
        !!step && typeof step.stage === 'string' && typeof step.status === 'string',
    ),
  };
}
