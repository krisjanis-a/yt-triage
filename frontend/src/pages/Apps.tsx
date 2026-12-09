import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Link, Navigate, useNavigate, useParams, useSearchParams } from 'react-router';

import { post } from '../api/client';
import { keys, queryClient, useApps, useMiniApp, useOutput, useOutputs } from '../api/queries';
import type { Job, MiniApp, Source } from '../api/types';
import { Async, Spinner, useTitle } from '../components/ui';
import { confirm } from '../lib/dialog';
import { localtime, since } from '../lib/format';
import { kick, useLiveState } from '../lib/jobs';
import { toast } from '../lib/toast';
import '../styles/apps.css';
import '../styles/app.css';

const OUTPUTS_ICON = (
  <svg viewBox="0 0 48 48">
    <rect x="13" y="5" width="26" height="32" rx="4" fill="#93c5fd" />
    <rect x="8" y="11" width="26" height="32" rx="4" fill="#3b82f6" />
    <path d="M14 21h14M14 27h14M14 33h9" stroke="#fff" strokeWidth="3" strokeLinecap="round" />
  </svg>
);

/** App icons are inline SVG strings defined in the Python app modules (trusted, not user content). */
const AppIcon = ({ svg }: { svg: string }) => <span className="ico" dangerouslySetInnerHTML={{ __html: svg }} />;

export function AppsPage() {
  useTitle('Apps');
  const q = useApps();
  return (
    <div className="p-apps">
      <Async q={q}>
        {(d) => (
          <div className="launcher" data-tour="apps.tiles">
            {d.apps.map((a) => (
              <Link key={a.name} className="tile" to={a.href || `/apps/${a.name}`} title={a.description}>
                <span className="ico">
                  <span style={{ display: 'contents' }} dangerouslySetInnerHTML={{ __html: a.icon }} />
                  {a.outputs > 0 && <span className="count" title="saved outputs">{a.outputs}</span>}
                </span>
                <span className="name">{a.title}</span>
              </Link>
            ))}
            <Link className="tile" to="/outputs" title="Every document the mini-apps, chat and MCP have saved">
              <span className="ico">
                {OUTPUTS_ICON}
                {d.total_outputs > 0 && <span className="count">{d.total_outputs}</span>}
              </span>
              <span className="name">Outputs</span>
            </Link>
          </div>
        )}
      </Async>
    </div>
  );
}

export function AppPage() {
  const { name = '' } = useParams();
  const q = useMiniApp(name);
  useTitle(q.data?.app.title);
  return (
    <div className="p-app">
      <div className="crumb"><Link to="/apps">← Apps</Link></div>
      <Async q={q}>
        {(d) => d.app.href  // an app with its own page (the curator)
          ? <Navigate to={d.app.href} replace />
          : <AppView key={name} app={d.app} playlists={d.playlists} outputs={d.outputs} />}
      </Async>
    </div>
  );
}

function AppView({ app, playlists, outputs }: {
  app: MiniApp;
  playlists: Source[];
  outputs: { id: number; title: string; created_at: string }[];
}) {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const jobKey = `app:${app.name}`;
  const label = app.uses_llm ? 'Run' : 'Generate report';
  const { data: st } = useLiveState();
  const job = st?.jobs.find((j) => j.key === jobKey);
  const submittedAt = useRef(0);   // jobs older than this are a previous run
  const watching = useRef(false);  // this page started the run or saw it running
  const [starting, setStarting] = useState(false);
  const [result, setResult] = useState<Job | null>(null);
  const [fresh, setFresh] = useState<number | null>(null);
  const [, tick] = useState(0);

  const current = job && job.started >= submittedAt.current ? job : undefined;
  const running = starting || current?.state === 'running';

  useEffect(() => {
    if (!current) return;
    if (current.state === 'running') {
      watching.current = true;
      setStarting(false);
      setResult(null);
    } else if (watching.current) {
      watching.current = false;
      setResult(current);
      if (current.output) {
        setFresh(current.output);
        void queryClient.invalidateQueries({ queryKey: keys.app(app.name) });
      }
    }
  }, [current?.state, current?.started]);  // transitions of this app's job only

  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [running]);

  const run = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const body = Object.fromEntries(new FormData(e.currentTarget).entries());
    submittedAt.current = Date.now() / 1000 - 2;  // 2 s clock slack
    watching.current = true;
    setStarting(true);
    setResult(null);
    try {
      const r = await post<{ started: boolean }>(`/api/apps/${app.name}`, body);
      if (!r.started) {
        toast('This app is already running', { type: 'warning' });
        submittedAt.current = 0;
      }
      kick();
    } catch (err) {
      watching.current = false;
      setStarting(false);
      toast((err as Error).message, { type: 'error' });
    }
  };

  const started = current?.state === 'running' ? current.started : submittedAt.current;
  return (
    <>
      <div className="apphead">
        <AppIcon svg={app.icon} />
        <div>
          <h1>{app.title} {!app.uses_llm && <span className="badge">no LLM cost</span>}</h1>
          <p className="muted">{app.description}</p>
        </div>
      </div>
      <div className="layout">
        <form className="card" onSubmit={(e) => void run(e)}>
          <fieldset disabled={running}>
            {app.fields.map((fld) => (
              <div key={fld.name}>
                <label htmlFor={`f-${fld.name}`}>{fld.label}</label>
                {fld.kind === 'playlist' ? (
                  playlists.length ? (
                    <select id={`f-${fld.name}`} name={fld.name} required defaultValue={params.get('playlist') || fld.default}>
                      {playlists.map((p) => <option key={p.id} value={p.id}>{p.title} ({p.item_count ?? 0})</option>)}
                    </select>
                  ) : (
                    <p className="hint">No playlists imported yet. <Link to="/playlists">Import one</Link> first.</p>
                  )
                ) : fld.kind === 'select' ? (
                  <select id={`f-${fld.name}`} name={fld.name} defaultValue={fld.default}>
                    {fld.options.map((o) => <option key={o}>{o}</option>)}
                  </select>
                ) : fld.kind === 'textarea' ? (
                  <textarea id={`f-${fld.name}`} name={fld.name} rows={4} placeholder={fld.help} defaultValue={fld.default} />
                ) : fld.kind === 'checkbox' ? (
                  <input id={`f-${fld.name}`} name={fld.name} type="checkbox" value="1" defaultChecked={!!fld.default}
                    style={{ width: 'auto' }} />
                ) : (
                  <input id={`f-${fld.name}`} name={fld.name} defaultValue={fld.default} placeholder={fld.help} />
                )}
              </div>
            ))}
            {!app.fields.length && <p className="muted small" style={{ marginTop: 0 }}>No options: it runs on your current data.</p>}
          </fieldset>
          <p style={{ marginBottom: 0 }}>
            <button className="primary" id="appbtn" disabled={running}>
              {running ? <><Spinner /> Running · {since(started || Date.now() / 1000)}</> : result ? 'Run again' : label}
            </button>
            {app.uses_llm && <span className="hint"> Uses the AI (summary model).</span>}
          </p>
          {running && (
            <div className="runstatus running" role="status">
              <b>Working on it…</b>
              <span className="muted">
                {current?.progress || 'starting'}. Usually under a minute; you can leave this page, the result is saved to Outputs.
              </span>
            </div>
          )}
          {!running && result && (
            <div className={`runstatus ${result.state}`} role="status">
              {result.state === 'error' ? (
                <><b>Run failed</b>{result.error || 'Unknown error'}<div className="acts muted small">Adjust the options and run again.</div></>
              ) : result.output ? (
                <>
                  <b>✓ Done in {Math.max(1, Math.round((result.finished ?? result.started) - result.started))}s</b>
                  Saved “{result.output_title}”.
                  <div className="acts">
                    <button type="button" className="primary" onClick={() => navigate(`/outputs/${result.output}`)}>Open result</button>
                    <a href={`/outputs/${result.output}.md`} className="small">Download .md</a>
                  </div>
                </>
              ) : (
                <><b>{result.state === 'warning' ? 'Finished with a warning' : '✓ Done'}</b>{result.error || result.summary || ''}</>
              )}
            </div>
          )}
        </form>
        <div className="card">
          <strong>Results</strong>
          <table className="list" style={{ marginTop: 6 }}>
            <tbody>
              {outputs.map((o) => (
                <tr key={o.id} className={o.id === fresh ? 'fresh' : undefined}>
                  <td><Link to={`/outputs/${o.id}`}>{o.title}</Link></td>
                  <td className="small muted">{localtime(o.created_at)}</td>
                  <td><a href={`/outputs/${o.id}.md`} className="small">.md</a></td>
                </tr>
              ))}
              {!outputs.length && <tr><td className="muted">Nothing yet. Results appear here when a run finishes.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}

export function OutputsPage() {
  useTitle('Outputs');
  const q = useOutputs();
  return (
    <>
      <div className="crumb"><Link to="/apps">← Apps</Link></div>
      <div className="card">
        <strong>Outputs</strong> <span className="muted small">documents saved by mini-apps, chat and MCP</span>
        <Async q={q}>
          {(rows) => (
            <table className="list" style={{ marginTop: 6 }}>
              <thead><tr><th>Title</th><th>From</th><th>Created</th><th /></tr></thead>
              <tbody>
                {rows.map((o) => (
                  <tr key={o.id}>
                    <td><Link to={`/outputs/${o.id}`}>{o.title}</Link></td>
                    <td className="small muted">{o.app_title ? <Link to={`/apps/${o.app}`}>{o.app_title}</Link> : o.app}</td>
                    <td className="small muted">{localtime(o.created_at)}</td>
                    <td><a href={`/outputs/${o.id}.md`} className="small">.md</a></td>
                  </tr>
                ))}
                {!rows.length && <tr><td colSpan={4} className="muted">Nothing yet.</td></tr>}
              </tbody>
            </table>
          )}
        </Async>
      </div>
    </>
  );
}

export function OutputPage() {
  const id = Number(useParams().id);
  const navigate = useNavigate();
  const q = useOutput(id);
  useTitle(q.data?.title);
  const del = async (title: string) => {
    if (!(await confirm({ title: 'Delete this document?', message: `${title} will be removed. This cannot be undone.`,
      ok: 'Delete', danger: true }))) return;
    try {
      await post(`/api/outputs/${id}/delete`);
      queryClient.removeQueries({ queryKey: keys.output(id) });
      void queryClient.invalidateQueries({ queryKey: keys.outputs });
      void queryClient.invalidateQueries({ queryKey: keys.apps });
      toast('Document deleted', { type: 'success' });
      navigate('/outputs');
    } catch (e) {
      toast((e as Error).message, { type: 'error' });
    }
  };
  return (
    <Async q={q}>
      {(o) => (
        <>
          <div className="crumb">
            {o.app_title ? <Link to={`/apps/${o.app}`}>← {o.app_title}</Link> : <Link to="/outputs">← Outputs</Link>}
          </div>
          <div className="card">
            <div className="bar">
              <h2 style={{ margin: 0 }}>{o.title}</h2>
              <span className="spacer" />
              <a className="btn" href={`/outputs/${o.id}.md`}>Download .md</a>
              <button onClick={() => navigator.clipboard.writeText(o.markdown).then(() => toast('Markdown copied', { type: 'success' }))}>
                Copy Markdown
              </button>
              <button onClick={() => void del(o.title)}>Delete</button>
            </div>
            <p className="muted small">{o.app_title || o.app} · {localtime(o.created_at)}</p>
            <div className="md" dangerouslySetInnerHTML={{ __html: o.html }} />
          </div>
        </>
      )}
    </Async>
  );
}
