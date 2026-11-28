import React, { useMemo, useState } from 'react';
import {
  Check,
  Copy,
  FileCode2,
  FolderTree,
  GitBranch,
  Layers,
  Search,
  ShieldCheck,
  Terminal,
} from 'lucide-react';
import {
  ARCHITECTURE_STAGES,
  DEPENDENCY_LIST,
  REFERENCE_REPO_AUDITS,
} from './data/jarvisArchitecture';

const RAW_JARVIS_FILES = import.meta.glob<string>(
  [
    '/JARVIS/**/*.py',
    '/JARVIS/**/*.yaml',
    '/JARVIS/**/*.html',
    '/JARVIS/**/*.css',
    '/JARVIS/**/*.js',
    '/JARVIS/**/*.md',
    '/JARVIS/**/*.txt',
    '/JARVIS/**/*.bat',
    '/JARVIS/**/*.ps1',
    '/JARVIS/.gitignore',
  ],
  {
    query: '?raw',
    import: 'default',
    eager: true,
  }
);

type SectionId = 'overview' | 'references' | 'files' | 'terminal' | 'setup';

interface TerminalLine {
  id: number;
  kind: 'system' | 'user' | 'jarvis';
  text: string;
}

const INITIAL_TERMINAL: TerminalLine[] = [
  {
    id: 1,
    kind: 'system',
    text: [
      '========================================',
      '             JARVIS',
      '       LOCAL AI ASSISTANT',
      '========================================',
      '',
      '[ SYSTEM ] Initializing Jarvis...',
      '',
      '[ OLLAMA ] Connected (local 127.0.0.1:11434)',
      '[ MODEL  ] qwen2.5:3b (Auto-detected Qwen model)',
      '[ VOICE  ] Continuous multi-segment STT & streaming Piper TTS ready (optional)',
      '[ MCP    ] Initialized (30 registered tools)',
      '[ SPOTIFY] Official Spotify Web API OAuth on 127.0.0.1:8765/callback (Windows fallback ready)',
      '[ MEMORY ] SQLite + FTS5 conversational memory & persistent permissions ready',
      '[ WEB UI ] http://127.0.0.1:8765 (default mode; --cli for terminal)',
      '',
      '----------------------------------------',
      'Jarvis is ready. Type /help, /status, /model, /voice, /tools, /permissions, or /exit.',
    ].join('\n'),
  },
];

export default function App() {
  const [activeSection, setActiveSection] = useState<SectionId>('overview');
  const [fileFilter, setFileFilter] = useState('');
  const [copiedPath, setCopiedPath] = useState<string | null>(null);
  const [terminalInput, setTerminalInput] = useState('');
  const [terminalLog, setTerminalLog] = useState<TerminalLine[]>(INITIAL_TERMINAL);
  const [simHistory, setSimHistory] = useState<Array<{ role: string; text: string }>>([]);

  const files = useMemo(() => {
    return Object.entries(RAW_JARVIS_FILES)
      .map(([fullPath, content]) => ({
        path: fullPath.replace(/^\/JARVIS\//, ''),
        content,
        lines: content.split('\n').length,
      }))
      .sort((a, b) => a.path.localeCompare(b.path));
  }, []);

  const filteredFiles = useMemo(() => {
    const q = fileFilter.trim().toLowerCase();
    if (!q) return files;
    return files.filter((f) => f.path.toLowerCase().includes(q));
  }, [files, fileFilter]);

  const [selectedFilePath, setSelectedFilePath] = useState<string>(() => {
    const preferred = files.find((f) => f.path === 'core/orchestrator.py');
    return preferred ? preferred.path : files[0]?.path ?? '';
  });

  const activeFile = useMemo(() => {
    return files.find((f) => f.path === selectedFilePath) ?? filteredFiles[0] ?? null;
  }, [files, filteredFiles, selectedFilePath]);

  const handleCopyCode = async (path: string, content: string) => {
    try {
      await navigator.clipboard.writeText(content);
      setCopiedPath(path);
      window.setTimeout(() => setCopiedPath(null), 1800);
    } catch {
      setCopiedPath(null);
    }
  };

  const runSimulatedCommand = (rawCommand: string) => {
    const trimmed = rawCommand.trim();
    if (!trimmed) return;

    const nextUserLine: TerminalLine = {
      id: Date.now(),
      kind: 'user',
      text: `You: ${trimmed}`,
    };

    const cmd = trimmed.toLowerCase();
    let reply = '';

    if (cmd === '/help') {
      reply = [
        'Available commands:',
        '  /help      - Show available Jarvis commands',
        '  /status    - Display Ollama, model, MCP, memory, and host status',
        '  /model     - Inspect local models, refresh detection (/model refresh), or switch (/model <name>)',
        '  /voice     - Inspect optional local voice subsystem configuration',
        '  /tools       - List registered MCP tools and security tiers',
        '  /permissions - Inspect remembered permissions (revoke via Settings -> Permissions)',
        '  /history     - Show recent messages saved in SQLite for this session',
        '  /clear       - Clear messages from the current session',
        '  /exit        - Exit Jarvis cleanly',
      ].join('\n');
    } else if (cmd === '/status') {
      reply = [
        'Jarvis System Status:',
        '  Provider   : ollama (Connected)',
        '  Model      : qwen2.5:3b',
        '  Web GUI    : http://127.0.0.1:8765 (Localhost only)',
        '  Voice      : Push-to-Talk / Piper / Wake Word (manual model setup)',
        '  MCP Tools  : 30 registered (System, Processes, Desktop/Spotify Web API, Confined Files, Web)',
        `  Memory DB  : JARVIS\\data\\jarvis.db (SQLite + FTS5 + Persistent Permissions, messages=${simHistory.length})`,
        '  Host       : Dynamic OS CPU / RAM / NVIDIA GTX 1650 VRAM detection',
      ].join('\n');
    } else if (cmd.startsWith('/model')) {
      reply = [
        'Active model: qwen2.5:3b',
        'Installed local models:',
        '  * qwen2.5:3b (auto-detected from local Ollama)',
        "Tip: Use '/model <installed_name>' to switch or '/model refresh' to re-scan.",
      ].join('\n');
    } else if (cmd === '/voice') {
      reply = [
        'Voice Subsystem: Configurable locally (no auto-downloads)',
        '  Voice Capture  : Continuous multi-segment Pause/Resume + VAD + Whisper.cpp',
        '  Text-to-Speech : Sentence-level streaming Piper ONNX with instant interruption',
        '  Wake Word      : openWakeWord ("Hey Jarvis", off by default)',
      ].join('\n');
    } else if (cmd === '/permissions') {
      reply = [
        'Three-Level Permission Policy:',
        '  Level 1 (Low Risk)    : Remembered per narrow scope after first approval (revocable)',
        '  Level 2 (Medium Risk) : Confirmed each time unless narrow time-limited consent chosen',
        '  Level 3 (High Risk)   : Always confirmed immediately before execution; never remembered',
      ].join('\n');
    } else if (cmd === '/tools') {
      reply = [
        'Registered MCP Tools (30):',
        '  System & Process : get_local_time, get_system_summary, get_memory_usage, get_cpu_usage, get_gpu_status, get_disk_usage, get_top_memory_processes, get_top_processes, inspect_process, stop_process [confirm]',
        '  Desktop & Spotify: list_installed_apps, open_application [confirm], open_folder [confirm], open_file [confirm], open_website [confirm], browser_open_url [confirm], media_control [confirm], spotify_control [confirm], spotify_status, spotify_devices',
        '  Confined Files   : list_files, search_files, read_text_file, create_text_file [confirm], rename_file [confirm], move_file [confirm], delete_file [high-risk confirm]',
        '  Online Web Tools : web_search (DuckDuckGo + Wikipedia fallback), fetch_webpage (SSRF-hardened), list_available_tools',
      ].join('\n');
    } else if (cmd === '/history') {
      if (simHistory.length === 0) {
        reply = 'No messages recorded in this session yet.';
      } else {
        reply = simHistory
          .map((item) => `  ${item.role === 'user' ? 'You' : 'Jarvis'}: ${item.text}`)
          .join('\n');
      }
    } else if (cmd === '/clear') {
      const count = simHistory.length;
      setSimHistory([]);
      reply = `Cleared ${count} message(s) from current session.`;
    } else if (cmd === '/exit') {
      reply = 'Shutting down Jarvis. Goodbye. (Preview terminal remains open for further inspection.)';
    } else if (cmd === 'what time is it' || cmd === 'what time is it?') {
      const now = new Date().toLocaleString();
      reply = `The current local time is ${now}. (Executed via MCP tool: get_local_time)`;
      setSimHistory((prev) => [
        ...prev,
        { role: 'user', text: trimmed },
        { role: 'assistant', text: reply },
      ]);
    } else {
      reply =
        'Preview note: Live LLM chat runs offline on your Windows machine via your local Ollama/Qwen instance when launched with start.bat. Try /status, /model, /voice, /tools, or "what time is it".';
      setSimHistory((prev) => [
        ...prev,
        { role: 'user', text: trimmed },
        { role: 'assistant', text: reply },
      ]);
    }

    const nextJarvisLine: TerminalLine = {
      id: Date.now() + 1,
      kind: 'jarvis',
      text: `Jarvis: ${reply}`,
    };

    setTerminalLog((prev) => [...prev, nextUserLine, nextJarvisLine]);
    setTerminalInput('');
  };

  const navItems: Array<{ id: SectionId; label: string; icon: React.ReactNode }> = [
    { id: 'overview', label: 'Architecture', icon: <Layers className="w-4 h-4" /> },
    { id: 'references', label: 'Reference Audit', icon: <GitBranch className="w-4 h-4" /> },
    { id: 'files', label: 'Project Files', icon: <FolderTree className="w-4 h-4" /> },
    { id: 'terminal', label: 'Terminal Preview', icon: <Terminal className="w-4 h-4" /> },
    { id: 'setup', label: 'Windows Setup', icon: <ShieldCheck className="w-4 h-4" /> },
  ];

  const sectionTitle: Record<SectionId, string> = {
    overview: 'System Architecture',
    references: 'Reference Repository Audit',
    files: 'Project Files',
    terminal: 'CLI Command Preview',
    setup: 'Windows & Voice Setup',
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 flex flex-col lg:flex-row">
      {/* Sidebar Navigation */}
      <aside className="w-full lg:w-64 shrink-0 bg-white border-b lg:border-b-0 lg:border-r border-slate-200 flex flex-col">
        <div className="px-6 py-5 border-b border-slate-200">
          <div className="text-base font-bold tracking-tight text-slate-900 whitespace-nowrap">
            Jarvis Local AI
          </div>
          <p className="mt-1 text-xs text-slate-500">
            Desktop Web GUI, Memory & Tools
          </p>
        </div>

        <nav className="p-3 flex lg:flex-col gap-1 overflow-x-auto">
          {navItems.map((item) => {
            const isActive = activeSection === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setActiveSection(item.id)}
                className={`flex items-center gap-2.5 px-3 py-2 text-sm font-medium rounded-md transition-colors whitespace-nowrap shrink-0 text-left ${
                  isActive
                    ? 'bg-slate-900 text-white'
                    : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                }`}
              >
                {item.icon}
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>

        <div className="hidden lg:block mt-auto p-5 border-t border-slate-200 text-xs text-slate-500 space-y-2">
          <div className="font-medium text-slate-700">Runtime Profile</div>
          <div className="font-mono tabular-nums space-y-1">
            <div className="flex justify-between">
              <span>System RAM</span>
              <span className="text-slate-900">Dynamic OS Read</span>
            </div>
            <div className="flex justify-between">
              <span>GPU VRAM</span>
              <span className="text-slate-900">4 GB (GTX 1650)</span>
            </div>
            <div className="flex justify-between">
              <span>Project Files</span>
              <span className="text-slate-900">{files.length}</span>
            </div>
            <div className="flex justify-between">
              <span>Unit Tests</span>
              <span className="text-emerald-700">58 / 58 Passed</span>
            </div>
          </div>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex-1 min-w-0 flex flex-col">
        {/* Top Bar */}
        <header className="bg-white border-b border-slate-200 px-6 py-4 flex items-center justify-between gap-6">
          <div className="flex items-center gap-2 text-sm text-slate-500 truncate">
            <span>JARVIS</span>
            <span aria-hidden="true">/</span>
            <span className="font-semibold text-slate-900 truncate">
              {sectionTitle[activeSection]}
            </span>
          </div>

          <button
            type="button"
            onClick={() => setActiveSection('files')}
            className="px-4 py-2 text-xs font-medium text-white bg-slate-900 rounded-md hover:bg-slate-800 transition-colors whitespace-nowrap shrink-0"
          >
            Browse Source Files
          </button>
        </header>

        <main className="flex-1 p-6 lg:p-8 max-w-6xl w-full mx-auto space-y-8">
          {activeSection === 'overview' && (
            <div className="space-y-8">
              <section className="space-y-3">
                <h1 className="text-2xl lg:text-3xl font-bold tracking-tight text-slate-900">
                  Local-First Personal AI Assistant for Windows
                </h1>
                <p className="text-sm lg:text-base text-slate-600 max-w-3xl leading-relaxed">
                  Built on your existing <code className="text-xs bg-slate-100 px-1.5 py-0.5 rounded">JARVIS/</code> foundation with a lightweight dark desktop Web GUI (<code className="text-xs bg-slate-100 px-1.5 py-0.5 rounded">127.0.0.1:8765</code>), continuous multi-segment voice capture, sentence-level streaming Piper TTS, official Spotify Web API OAuth &amp; verified playback (with Windows fallback), real web search/fetch, and 30 guarded MCP tools.
                </p>
              </section>

              {/* Key Metrics Row */}
              <section className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                <div className="bg-white border border-slate-200 rounded-lg p-5">
                  <div className="text-xs text-slate-500">Desktop Web GUI</div>
                  <div className="mt-1.5 text-lg font-semibold text-slate-900">SSE + Spotify OAuth</div>
                  <div className="mt-1 text-xs text-slate-500">127.0.0.1:8765 · Zero Electron bloat</div>
                </div>
                <div className="bg-white border border-slate-200 rounded-lg p-5">
                  <div className="text-xs text-slate-500">Voice Pipeline</div>
                  <div className="mt-1.5 text-lg font-semibold text-slate-900">Continuous + Streaming</div>
                  <div className="mt-1 text-xs text-slate-500">Pause/Resume STT &amp; sentence Piper TTS</div>
                </div>
                <div className="bg-white border border-slate-200 rounded-lg p-5">
                  <div className="text-xs text-slate-500">Windows, Spotify &amp; Web</div>
                  <div className="mt-1.5 text-lg font-semibold text-slate-900">30 Guarded Tools</div>
                  <div className="mt-1 text-xs text-slate-500">Spotipy verified playback &amp; SSRF guards</div>
                </div>
                <div className="bg-white border border-slate-200 rounded-lg p-5">
                  <div className="text-xs text-slate-500">Verification</div>
                  <div className="mt-1.5 text-lg font-semibold text-emerald-700 font-mono tabular-nums">
                    58 / 58 Tests OK
                  </div>
                  <div className="mt-1 text-xs text-slate-500">Executed in Python 3.11</div>
                </div>
              </section>

              {/* Modular Architecture Breakdown */}
              <section className="bg-white border border-slate-200 rounded-lg overflow-hidden">
                <div className="px-6 py-4 border-b border-slate-200 flex items-center justify-between">
                  <h2 className="text-base font-semibold text-slate-900">
                    System Pipeline & Module Responsibilities
                  </h2>
                  <span className="text-xs text-slate-500">6 Core Subsystems</span>
                </div>
                <div className="divide-y divide-slate-200">
                  {ARCHITECTURE_STAGES.map((stage) => (
                    <div
                      key={stage.step}
                      className="px-6 py-4 grid grid-cols-1 md:grid-cols-12 gap-3 items-start"
                    >
                      <div className="md:col-span-4">
                        <div className="text-sm font-semibold text-slate-900">
                          {stage.step}. {stage.title}
                        </div>
                        <div className="mt-1 text-xs font-mono text-slate-500">
                          {stage.modulePath}
                        </div>
                      </div>
                      <div className="md:col-span-6 text-sm text-slate-600 leading-relaxed">
                        {stage.summary}
                      </div>
                      <div className="md:col-span-2 md:text-right text-xs font-medium text-slate-700">
                        {stage.phaseStatus}
                      </div>
                    </div>
                  ))}
                </div>
              </section>

              {/* Dependencies Table */}
              <section className="bg-white border border-slate-200 rounded-lg overflow-hidden">
                <div className="px-6 py-4 border-b border-slate-200">
                  <h2 className="text-base font-semibold text-slate-900">
                    Lightweight Dependency Strategy
                  </h2>
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-left border-collapse">
                    <thead>
                      <tr className="border-b border-slate-200 bg-slate-50 text-xs font-medium text-slate-500">
                        <th className="px-6 py-3">Package</th>
                        <th className="px-6 py-3">Scope</th>
                        <th className="px-6 py-3">Purpose</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200 text-sm">
                      {DEPENDENCY_LIST.map((dep) => (
                        <tr key={dep.name} className="hover:bg-slate-50/70">
                          <td className="px-6 py-3 font-mono text-xs text-slate-900 whitespace-nowrap">
                            {dep.name}
                          </td>
                          <td className="px-6 py-3 text-xs text-slate-600 whitespace-nowrap">
                            {dep.scope}
                          </td>
                          <td className="px-6 py-3 text-slate-600">{dep.purpose}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </div>
          )}

          {activeSection === 'references' && (
            <div className="space-y-6">
              <div>
                <h1 className="text-2xl font-bold tracking-tight text-slate-900">
                  Open-Source Reference Repository Inspection
                </h1>
                <p className="mt-1.5 text-sm text-slate-600 max-w-3xl">
                  Each reference repository was audited for architecture, dependencies, and license compatibility before building Phase 1. Use <code className="text-xs bg-slate-100 px-1.5 py-0.5 rounded">scripts/clone_references.ps1</code> on Windows to clone them safely into <code className="text-xs bg-slate-100 px-1.5 py-0.5 rounded">vendor/references/</code>.
                </p>
              </div>

              <div className="bg-white border border-slate-200 rounded-lg divide-y divide-slate-200">
                {REFERENCE_REPO_AUDITS.map((repo) => (
                  <div key={repo.name} className="p-6 space-y-3">
                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                      <h2 className="text-base font-semibold text-slate-900">{repo.name}</h2>
                      <div className="text-xs text-slate-500 font-mono">
                        {repo.github} · License: {repo.license}
                      </div>
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
                      <div>
                        <div className="text-xs font-semibold text-slate-700 mb-1">
                          Reused Architectural Patterns
                        </div>
                        <p className="text-slate-600 leading-relaxed">{repo.reusedArchitecture}</p>
                      </div>
                      <div>
                        <div className="text-xs font-semibold text-slate-700 mb-1">
                          Intentionally Excluded
                        </div>
                        <p className="text-slate-600 leading-relaxed">{repo.excludedParts}</p>
                      </div>
                    </div>
                    <div className="text-xs text-slate-500 font-mono pt-1">
                      Jarvis integration points: {repo.integrationTarget}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {activeSection === 'files' && (
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
              {/* File List */}
              <div className="lg:col-span-4 bg-white border border-slate-200 rounded-lg overflow-hidden">
                <div className="p-3 border-b border-slate-200">
                  <div className="relative">
                    <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                    <input
                      type="text"
                      value={fileFilter}
                      onChange={(e) => setFileFilter(e.target.value)}
                      placeholder="Filter files..."
                      className="w-full pl-9 pr-3 py-2 text-sm bg-slate-50 border border-slate-200 rounded-md focus:outline-none focus:border-slate-400"
                    />
                  </div>
                </div>
                <div className="max-h-[600px] overflow-y-auto divide-y divide-slate-100">
                  {filteredFiles.map((file) => {
                    const isSelected = activeFile?.path === file.path;
                    return (
                      <button
                        key={file.path}
                        type="button"
                        onClick={() => setSelectedFilePath(file.path)}
                        className={`w-full px-4 py-2.5 flex items-center justify-between gap-3 text-left text-xs transition-colors ${
                          isSelected
                            ? 'bg-slate-900 text-white font-medium'
                            : 'text-slate-700 hover:bg-slate-50'
                        }`}
                      >
                        <span className="flex items-center gap-2 truncate font-mono">
                          <FileCode2 className="w-3.5 h-3.5 shrink-0 opacity-75" />
                          <span className="truncate">{file.path}</span>
                        </span>
                        <span
                          className={`font-mono tabular-nums shrink-0 ${
                            isSelected ? 'text-slate-300' : 'text-slate-400'
                          }`}
                        >
                          {file.lines}L
                        </span>
                      </button>
                    );
                  })}
                  {filteredFiles.length === 0 && (
                    <div className="p-6 text-center text-xs text-slate-500">
                      No matching files in JARVIS/.
                    </div>
                  )}
                </div>
              </div>

              {/* Code Viewer */}
              <div className="lg:col-span-8 bg-white border border-slate-200 rounded-lg overflow-hidden">
                {activeFile ? (
                  <>
                    <div className="px-5 py-3 border-b border-slate-200 flex items-center justify-between gap-4 bg-slate-50">
                      <div className="font-mono text-xs font-medium text-slate-800 truncate">
                        JARVIS/{activeFile.path}
                      </div>
                      <button
                        type="button"
                        onClick={() => handleCopyCode(activeFile.path, activeFile.content)}
                        className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-200 rounded-md hover:bg-slate-100 transition-colors whitespace-nowrap shrink-0"
                      >
                        {copiedPath === activeFile.path ? (
                          <>
                            <Check className="w-3.5 h-3.5 text-emerald-600" />
                            <span>Copied</span>
                          </>
                        ) : (
                          <>
                            <Copy className="w-3.5 h-3.5" />
                            <span>Copy File</span>
                          </>
                        )}
                      </button>
                    </div>
                    <pre className="p-5 text-xs leading-relaxed font-mono text-slate-800 overflow-x-auto max-h-[600px] bg-white">
                      <code>{activeFile.content}</code>
                    </pre>
                  </>
                ) : (
                  <div className="p-8 text-sm text-slate-500">Select a file to inspect its code.</div>
                )}
              </div>
            </div>
          )}

          {activeSection === 'terminal' && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-4">
                <div>
                  <h1 className="text-2xl font-bold tracking-tight text-slate-900">
                    Phase 1 Terminal Interface Preview
                  </h1>
                  <p className="mt-1 text-sm text-slate-600">
                    Interactive preview of the Jarvis CLI commands. Actual local Qwen inference runs offline on your Windows PC via <code className="text-xs bg-slate-100 px-1.5 py-0.5 rounded">start.bat</code>.
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  {['/help', '/status', '/model', '/voice', '/tools'].map((cmd) => (
                    <button
                      key={cmd}
                      type="button"
                      onClick={() => runSimulatedCommand(cmd)}
                      className="px-3 py-1.5 text-xs font-mono font-medium text-slate-700 bg-white border border-slate-200 rounded-md hover:bg-slate-100 transition-colors whitespace-nowrap"
                    >
                      {cmd}
                    </button>
                  ))}
                </div>
              </div>

              <div className="bg-slate-950 text-slate-100 rounded-lg border border-slate-800 overflow-hidden">
                <div className="p-5 font-mono text-xs leading-relaxed space-y-4 max-h-[460px] overflow-y-auto whitespace-pre-wrap">
                  {terminalLog.map((entry) => (
                    <div
                      key={entry.id}
                      className={
                        entry.kind === 'user'
                          ? 'text-sky-300 font-medium'
                          : entry.kind === 'system'
                            ? 'text-slate-300'
                            : 'text-slate-100'
                      }
                    >
                      {entry.text}
                    </div>
                  ))}
                </div>
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    runSimulatedCommand(terminalInput);
                  }}
                  className="border-t border-slate-800 px-4 py-3 flex items-center gap-3 bg-slate-900"
                >
                  <span className="font-mono text-xs text-slate-400 shrink-0">You:</span>
                  <input
                    type="text"
                    value={terminalInput}
                    onChange={(e) => setTerminalInput(e.target.value)}
                    placeholder="Type /status, /model, /voice, /tools, or 'what time is it'..."
                    className="flex-1 bg-transparent text-xs font-mono text-white placeholder:text-slate-500 focus:outline-none"
                  />
                  <button
                    type="submit"
                    className="px-3 py-1.5 text-xs font-medium bg-white text-slate-900 rounded hover:bg-slate-200 transition-colors whitespace-nowrap shrink-0"
                  >
                    Send
                  </button>
                </form>
              </div>
            </div>
          )}

          {activeSection === 'setup' && (
            <div className="space-y-6">
              <div>
                <h1 className="text-2xl font-bold tracking-tight text-slate-900">
                  Windows Local Setup & GitHub Workflow
                </h1>
                <p className="mt-1.5 text-sm text-slate-600 max-w-3xl">
                  Follow these steps after pulling the <code className="text-xs bg-slate-100 px-1.5 py-0.5 rounded">JARVIS/</code> folder onto your Windows 10/11 PC.
                </p>
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                <section className="bg-white border border-slate-200 rounded-lg p-6 space-y-4">
                  <h2 className="text-base font-semibold text-slate-900">
                    1. Launch Jarvis on Windows
                  </h2>
                  <p className="text-sm text-slate-600">
                    Ensure Ollama is running locally with your Qwen model, then double-click <code className="text-xs bg-slate-100 px-1.5 py-0.5 rounded">start.bat</code> inside <code className="text-xs bg-slate-100 px-1.5 py-0.5 rounded">JARVIS/</code>.
                  </p>
                  <pre className="p-4 bg-slate-950 text-slate-100 rounded-md font-mono text-xs overflow-x-auto">
{`cd JARVIS
start.bat

# Terminal-only mode:
python main.py --cli

# Non-interactive startup diagnostics:
python main.py --check

# Run full test suite (58 tests):
python -m unittest discover -s tests -v`}
                  </pre>
                </section>

                <section className="bg-white border border-slate-200 rounded-lg p-6 space-y-4">
                  <h2 className="text-base font-semibold text-slate-900">
                    2. Official Spotify Web API (Optional)
                  </h2>
                  <p className="text-sm text-slate-600">
                    Add <code className="text-xs bg-slate-100 px-1.5 py-0.5 rounded">http://127.0.0.1:8765/callback</code> in your Spotify Developer Dashboard, set credentials via environment variables, and connect inside Jarvis Settings.
                  </p>
                  <pre className="p-4 bg-slate-950 text-slate-100 rounded-md font-mono text-xs overflow-x-auto">
{`pip install spotipy
setx SPOTIFY_CLIENT_ID "your_client_id"
setx SPOTIFY_CLIENT_SECRET "your_client_secret"

# Optional: clone reference repositories locally
powershell -ExecutionPolicy Bypass -File .\\scripts\\clone_references.ps1`}
                  </pre>
                </section>
              </div>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
