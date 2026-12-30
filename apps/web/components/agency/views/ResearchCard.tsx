"use client";

import { useState } from 'react';
import { RESEARCH_AREAS, type KnowledgeCapsuleMeta, type ResearchStatus } from '@amc/shared';
import {
  addSource, askQuestion, getResearch, linkSource, listSources, reviewSource, saveDocument, type ResearchArea, type RightsClass, type SeenDocument,
} from '../../../lib/api/research';
import { labelOf } from '../../../lib/agency/status';
import { refusal, reviewed } from '../../../lib/agency/work';
import { Badge, Button, Card, Empty, ErrorNote, Field, RunnerOutput, Skeleton, inputClass, useLoad, useRunner } from '../ui';

type Question = ResearchStatus['questions'][number];
type Run = ReturnType<typeof useRunner>;

const RIGHTS: { value: RightsClass; label: string }[] = [
  { value: 'UNKNOWN', label: 'Not sure' },
  { value: 'SUMMARY_ONLY', label: 'Summary in our own words' },
  { value: 'LICENSED', label: 'We have permission to use it' },
  { value: 'OPEN_LICENSE', label: 'Openly licensed' },
];
const BLANK = { uri: '', text: '', rights: 'UNKNOWN' as RightsClass, published: '' };

export function QuestionList({ questions }: { questions: Question[] }) {
  if (questions.length === 0) return <Empty title="No research questions yet">Save a brief under Missions, or ask your own question below.</Empty>;
  return (
    <ul className="flex flex-col divide-y divide-line">
      {questions.map((q) => (
        <li key={q.question_id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm text-fg">
          <span className="min-w-0 break-words">{q.text}</span><Badge status={q.status} />
        </li>
      ))}
    </ul>
  );
}

function AskQuestion({ projectId, runner, onDone }: { projectId: string; runner: Run; onDone: () => void }) {
  const [text, setText] = useState('');
  const [area, setArea] = useState<ResearchArea>('market');
  const ask = async (): Promise<string> => {
    await askQuestion(projectId, area, text.trim());
    setText('');
    onDone();
    return 'Question added';
  };
  return (
    <fieldset className="flex flex-col gap-3">
      <legend className="mb-2 text-sm font-semibold text-fg-strong">Ask your own question</legend>
      <Field label="Question" htmlFor="rq-text"><input id="rq-text" maxLength={500} value={text} onChange={(e) => setText(e.target.value)} className={inputClass} /></Field>
      <Field label="About" htmlFor="rq-area">
        <select id="rq-area" value={area} onChange={(e) => setArea(e.target.value as ResearchArea)} className={inputClass}>
          {RESEARCH_AREAS.map((a) => <option key={a} value={a}>{labelOf(a)}</option>)}
        </select>
      </Field>
      <div><Button disabled={runner.busy || text.trim().length < 8} onClick={() => runner.run('Add question', ask)}>Add question</Button></div>
    </fieldset>
  );
}

function NewSourceFields({ source, onChange }: { source: typeof BLANK; onChange: (source: typeof BLANK) => void }) {
  return (
    <>
      <Field label="Where it is from" hint="A web address, document name or person. It is recorded, not visited." htmlFor="src-uri">
        <input id="src-uri" maxLength={2000} value={source.uri} onChange={(e) => onChange({ ...source, uri: e.target.value })} className={inputClass} />
      </Field>
      <Field label="What it says" hint="Full sentences. Only short claims taken from this text are kept." htmlFor="src-text">
        <textarea id="src-text" rows={4} maxLength={20000} value={source.text} onChange={(e) => onChange({ ...source, text: e.target.value })} className={inputClass} />
      </Field>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="May we use it?" htmlFor="src-rights">
          <select id="src-rights" value={source.rights} onChange={(e) => onChange({ ...source, rights: e.target.value as RightsClass })} className={inputClass}>
            {RIGHTS.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
          </select>
        </Field>
        <Field label="Published on (if known)" hint="Otherwise today is recorded as the day you read it." htmlFor="src-date">
          <input id="src-date" type="date" value={source.published} onChange={(e) => onChange({ ...source, published: e.target.value })} className={inputClass} />
        </Field>
      </div>
    </>
  );
}

function AddSource({ projectId, questions, sources, runner, onDone }: {
  projectId: string; questions: Question[]; sources: KnowledgeCapsuleMeta[]; runner: Run; onDone: () => void;
}) {
  const [chosen, setChosen] = useState('');
  const [existing, setExisting] = useState('');
  const [source, setSource] = useState(BLANK);
  const question = questions.find((q) => q.question_id === chosen) ?? questions[0];
  if (!question) return null;
  const save = async (): Promise<string> => {
    if (existing) await linkSource(projectId, question.question_id, existing);
    else {
      const item = await addSource(projectId, { ...source, uri: source.uri.trim(), questionId: question.question_id, area: question.area });
      if (item.status === 'REJECTED') throw new Error(`the source was not used: ${refusal(item.rejection_reasons)}`);
    }
    setSource(BLANK); setExisting('');
    onDone();
    return existing ? 'Source linked to the question' : 'Source added. A reviewer must accept it before it counts.';
  };
  const ready = existing !== '' || (source.uri.trim() !== '' && source.text.trim() !== '');
  return (
    <fieldset className="flex flex-col gap-3">
      <legend className="mb-2 text-sm font-semibold text-fg-strong">Answer a question with a source</legend>
      <Field label="Question to answer" htmlFor="src-question">
        <select id="src-question" value={question.question_id} onChange={(e) => setChosen(e.target.value)} className={inputClass}>
          {questions.map((q) => <option key={q.question_id} value={q.question_id}>{q.text}</option>)}
        </select>
      </Field>
      {sources.length > 0 && (
        <Field label="Source" htmlFor="src-existing">
          <select id="src-existing" value={existing} onChange={(e) => setExisting(e.target.value)} className={inputClass}>
            <option value="">A new source</option>
            {sources.map((s) => <option key={s.item_id} value={s.item_id}>{s.source_uri}</option>)}
          </select>
        </Field>
      )}
      {existing === '' && <NewSourceFields source={source} onChange={setSource} />}
      <div><Button disabled={runner.busy || !ready} onClick={() => runner.run('Add source', save)}>{existing ? 'Use this source' : 'Add source'}</Button></div>
    </fieldset>
  );
}

export function SourceReview({ sources, canReview, busy, onReview }: {
  sources: KnowledgeCapsuleMeta[]; canReview: boolean; busy: boolean; onReview: (source: KnowledgeCapsuleMeta, accept: boolean) => void;
}) {
  const waiting = sources.filter((s) => s.status === 'AWAITING_REVIEW');
  if (waiting.length === 0) return null;
  return (
    <div>
      <h3 className="text-sm font-semibold text-fg-strong">Sources waiting for review</h3>
      <p className="text-xs text-fg">{canReview ? 'Accept a source only if you have checked it yourself. Someone else must accept one you added.' : 'Ask an approver to review these; your role cannot.'}</p>
      <ul className="mt-2 flex flex-col divide-y divide-line">
        {waiting.map((s) => (
          <li key={s.item_id} className="flex flex-col gap-2 py-2 text-sm text-fg">
            <span className="break-words font-medium text-fg-strong">{s.source_uri}</span>
            <ul className="list-disc pl-5">{s.claims.map((c) => <li key={c.text} className="break-words">{c.text}</li>)}</ul>
            {canReview && (
              <span className="flex flex-wrap gap-2">
                <Button disabled={busy} onClick={() => onReview(s, true)}>Accept<span className="sr-only"> {s.source_uri}</span></Button>
                <Button variant="ghost" disabled={busy} onClick={() => onReview(s, false)}>Reject<span className="sr-only"> {s.source_uri}</span></Button>
              </span>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

function Findings({ projectId, open, current, onSaved }: { projectId: string; open: number; current: SeenDocument | null; onSaved: () => void }) {
  const [text, setText] = useState('');
  const runner = useRunner();
  const save = async (): Promise<string> => {
    const version = await saveDocument(projectId, 'research_brief', text.trim(), current);
    setText('');
    onSaved();
    return `Findings saved to the project (version ${version})`;
  };
  return (
    <>
      {current && <p className="text-sm text-fg">This project has findings (version {current.version}). Saving writes them again as version {current.version + 1}.</p>}
      <Field label="Findings" htmlFor="findings"
        hint={open > 0 ? `${open} question(s) have no verified answer yet. Say so in the findings.` : 'What the sources support, and what stays unknown.'}>
        <textarea id="findings" rows={4} maxLength={20000} value={text} onChange={(e) => setText(e.target.value)} className={inputClass} />
      </Field>
      <div><Button disabled={runner.busy || !text.trim()} onClick={() => runner.run('Save findings', save)}>Save findings</Button></div>
      <RunnerOutput message={runner.message} error={runner.error} />
    </>
  );
}

/** Mount with key={projectId}: the text must never outlive the project it was typed for. */
export function ResearchCard({ projectId, canReview, findings, onSaved }: { projectId: string; canReview: boolean; findings: SeenDocument | null; onSaved: () => void }) {
  const research = useLoad(() => getResearch(projectId), [projectId]);
  const sources = useLoad(() => listSources(projectId), [projectId]);
  const runner = useRunner();
  const reload = () => { research.reload(); sources.reload(); };
  const questions = research.data?.questions ?? [];
  const usable = (sources.data ?? []).filter((s) => s.status !== 'REJECTED');
  const review = (source: KnowledgeCapsuleMeta, accept: boolean) => runner.run('Review source', async () => {
    const floor = await reviewSource(projectId, source.item_id, accept);
    reload();
    return reviewed(accept, source.evidence_score, floor);
  });
  const error = research.error ?? sources.error;
  return (
    <Card id="research" title="Research" description="Questions, the sources that answer them, and the findings. You supply the sources; nothing is looked up for you.">
      {error && <ErrorNote error={error} onRetry={reload} />}
      {!research.data && !error && <Skeleton />}
      {research.data && <QuestionList questions={questions} />}
      <SourceReview sources={usable} canReview={canReview} busy={runner.busy} onReview={review} />
      <div className="grid gap-6 lg:grid-cols-2">
        <AddSource projectId={projectId} questions={questions} sources={usable} runner={runner} onDone={reload} />
        <AskQuestion projectId={projectId} runner={runner} onDone={reload} />
      </div>
      <RunnerOutput message={runner.message} error={runner.error} />
      <Findings projectId={projectId} open={questions.filter((q) => q.status === 'UNRESOLVED' || q.status === 'PROVISIONAL').length} current={findings} onSaved={onSaved} />
    </Card>
  );
}
