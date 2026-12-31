import { describe, expect, it } from 'vitest';
import {
  processingReasonKey,
  processingStageKey,
  processingStatusKey,
  safeProcessingDetails,
} from './processingDetails';

describe('processing details presentation', () => {
  it('maps known pipeline values to localized keys and hides unknown identifiers', () => {
    expect(processingStageKey('parse.airline')).toBe('received.stage.parse_airline');
    expect(processingStatusKey('matched')).toBe('received.status.matched');
    expect(processingReasonKey('no_rule')).toBe('received.reason.no_rule');
    expect(processingStageKey('new.stage')).toBe('received.stage.other');
    expect(processingStatusKey('new.status')).toBe('received.status.other');
    expect(processingReasonKey('private/raw reason')).toBe('received.reason.other');
  });

  it('accepts absent old-row details and filters malformed steps and timing', () => {
    expect(safeProcessingDetails(null)).toBeNull();
    expect(
      safeProcessingDetails({
        parser_version: 'v1',
        duration_ms: Number.NaN,
        steps: [null, { stage: 'routing', status: 'complete' }, { stage: 4, status: 'error' }],
      } as never),
    ).toEqual({ durationMs: 0, parserVersion: 'v1', steps: [{ stage: 'routing', status: 'complete' }] });
  });
});
