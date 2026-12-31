<script lang="ts">
  /* The mails a person sent to their Partiu address and what became of each
   * (backend/received_emails): on the welcome card and its own page. */
  import { receivedEmailsApi, type ReceivedEmail } from '../api/client';
  import { t, locale } from '../lib/i18n';
  import { explain } from '../lib/receivedEmails';
  import {
    processingReasonKey,
    processingStageKey,
    processingStatusKey,
    safeProcessingDetails,
  } from '../lib/processingDetails';

  interface Props {
    items: ReceivedEmail[];
    /** Called once a mail was removed from the list on the server. */
    ondismiss?: (messageId: string) => void;
    onreupload?: (messageId: string, file: File) => void;
    onmanualreview?: (messageId: string, file: File) => void;
    onreport?: (messageId: string) => void;
    busyMessageId?: string | null;
  }
  const { items, ondismiss, onreupload, onmanualreview, onreport, busyMessageId = null }: Props = $props();

  async function dismiss(messageId: string) {
    try {
      await receivedEmailsApi.dismiss([messageId]);
      ondismiss?.(messageId);
    } catch {
      // Still listed: the tap can be tried again.
    }
  }

  /** "LATAM Airlines" <info@latam.com> → LATAM Airlines; a bare address stays. */
  function who(sender: string | null): string {
    if (!sender) return '';
    const name = sender.replace(/<[^>]*>/, '').replace(/"/g, '').trim();
    return name || sender.replace(/[<>]/g, '').trim();
  }

  function when(iso: string): string {
    try {
      return new Date(iso).toLocaleString($locale ?? undefined, {
        day: 'numeric',
        month: 'short',
        hour: '2-digit',
        minute: '2-digit',
      });
    } catch {
      return '';
    }
  }
</script>

<ul class="received-list" data-testid="received-list">
  {#each items as item (item.message_id)}
    {@const e = explain(item)}
    {@const processing = safeProcessingDetails(item.processing_details)}
    <li class="received-item tone-{e.tone}" data-testid="received-item">
      <span class="received-dot" aria-hidden="true"></span>
      <div class="received-body">
        <div class="received-subject">{item.subject || $t('received.no_subject')}</div>
        <div class="received-meta">{who(item.sender)} · {when(item.received_at)}</div>
        <p class="received-text">{$t(e.key, { values: e.values })}</p>
        {#if e.href && e.actionKey}
          <a class="received-action" href={e.href}
            >{$t(e.actionKey, { values: { trip: item.trip_name ?? '' } })} →</a
          >
        {/if}
        {#if processing}
          <details class="processing-details" data-testid="processing-details">
            <summary>{$t('received.processing_summary')}</summary>
            <div class="processing-content">
              <p class="processing-meta">
                {$t('received.processing_meta', {
                  values: { version: processing.parserVersion || $t('received.processing_unknown'), duration: processing.durationMs },
                })}
              </p>
              {#if processing.steps.length}
                <ol>
                  {#each processing.steps as step, index (index)}
                    {@const reasonKey = processingReasonKey(step.reason)}
                    <li>
                      <span class="processing-stage">{$t(processingStageKey(step.stage))}</span>
                      {#if !(step.status === 'skipped' && step.reason === 'no_match')}
                        <span class="processing-status">{$t(processingStatusKey(step.status))}</span>
                      {/if}
                      {#if step.airline}<span class="processing-airline">{step.airline}</span>{/if}
                      {#if typeof step.count === 'number' && Number.isFinite(step.count) && step.count > 0}
                        <span class="processing-count">{$t('received.processing_count', { values: { count: Math.round(step.count) } })}</span>
                      {/if}
                      {#if reasonKey}<span class="processing-reason">{$t(reasonKey)}</span>{/if}
                    </li>
                  {/each}
                </ol>
              {:else}
                <p>{$t('received.processing_empty')}</p>
              {/if}
            </div>
          </details>
        {/if}
        {#if item.reason === 'incomplete_legs'}
          {#if e.href !== '#/review-emails'}
            <a class="received-action" href="#/review-emails">{$t('received.review_action')} →</a>
          {/if}
          {#if onreport}
            <button class="received-action received-action-button" disabled={busyMessageId === item.message_id} onclick={() => onreport?.(item.message_id)}>
              {$t(busyMessageId === item.message_id ? 'received.reported' : 'received.report_incomplete')}
            </button>
          {/if}
        {/if}
        {#if onreupload}
          <label class="received-action received-upload-label" for="received-eml-{item.message_id}">
            {$t('received.reupload')}
          </label>
          <input id="received-eml-{item.message_id}" class="received-file" type="file" accept=".eml,message/rfc822" disabled={busyMessageId === item.message_id}
            aria-label={$t('received.reupload')} onchange={(event) => {
              const file = (event.currentTarget as HTMLInputElement).files?.[0];
              if (file) onreupload?.(item.message_id, file);
              (event.currentTarget as HTMLInputElement).value = '';
            }} />
          <span class="received-text">{$t('received.reupload_help')}</span>
        {/if}
        {#if onmanualreview && item.reason === 'incomplete_legs'}
          <label class="received-action received-upload-label" for="received-ai-eml-{item.message_id}">
            {$t('received.review_with_ai')}
          </label>
          <input id="received-ai-eml-{item.message_id}" class="received-file" type="file" accept=".eml,message/rfc822" disabled={busyMessageId === item.message_id}
            aria-label={$t('received.review_with_ai')} onchange={(event) => {
              const file = (event.currentTarget as HTMLInputElement).files?.[0];
              if (file) onmanualreview?.(item.message_id, file);
              (event.currentTarget as HTMLInputElement).value = '';
            }} />
          <span class="received-text">{$t('received.review_with_ai_help')}</span>
        {/if}
      </div>
      <button
        class="received-dismiss"
        aria-label={$t('received.dismiss')}
        title={$t('received.dismiss')}
        data-testid="received-dismiss"
        onclick={() => dismiss(item.message_id)}>×</button
      >
    </li>
  {/each}
</ul>

<style>
  .received-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: var(--space-sm);
  }
  .received-item {
    display: flex;
    gap: 10px;
    padding: 12px 14px;
    border: 1px solid var(--border);
    border-radius: var(--radius-lg);
    background: var(--bg-card);
  }
  .received-dot {
    flex: none;
    width: 8px;
    height: 8px;
    margin-top: 7px;
    border-radius: 50%;
    background: var(--success, #10b981);
  }
  .tone-warn .received-dot {
    background: var(--warning, #f59e0b);
  }
  .tone-error .received-dot {
    background: var(--danger, #ef4444);
  }
  .received-body {
    flex: 1;
    min-width: 0;
  }
  .received-subject {
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .received-meta {
    font-size: 0.8rem;
    color: var(--text-secondary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .received-text {
    margin: 6px 0 0;
    font-size: 0.9rem;
  }
  .received-dismiss {
    flex: none;
    align-self: flex-start;
    width: 32px;
    height: 32px;
    margin: -6px -6px 0 0;
    border: none;
    border-radius: 50%;
    background: none;
    color: var(--text-secondary);
    font-size: 1.3rem;
    line-height: 1;
    cursor: pointer;
  }
  .received-dismiss:hover {
    background: var(--bg-subtle);
    color: var(--text-primary);
  }
  .received-action {
    display: inline-block;
    margin-top: 6px;
    font-weight: 600;
    color: var(--text-primary);
    text-decoration: underline;
  }
  .processing-details {
    margin-top: 8px;
    font-size: 0.82rem;
    color: var(--text-secondary);
  }
  .processing-details summary {
    width: fit-content;
    cursor: pointer;
    color: var(--text-primary);
    text-decoration: underline;
    text-underline-offset: 2px;
  }
  .processing-content { padding: 4px 0 0 2px; }
  .processing-meta { margin: 0 0 4px; }
  .processing-content ol { margin: 0; padding-left: 1.25rem; }
  .processing-content li { padding: 2px 0; }
  .processing-status, .processing-airline, .processing-count, .processing-reason { margin-left: 6px; }
  .received-action-button,
  .received-upload-label {
    border: 0;
    background: transparent;
    padding: 0;
    font: inherit;
    cursor: pointer;
  }
  .received-file {
    display: block;
    margin-top: 6px;
    font-size: 0.8rem;
    max-width: 100%;
  }
</style>
