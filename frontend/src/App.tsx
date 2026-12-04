import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  BookOpen,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clapperboard,
  FolderKanban,
  Headphones,
  Loader2,
  PanelLeftClose,
  PanelLeftOpen,
  Rocket,
  Settings,
  Sparkles,
  XCircle,
} from 'lucide-react';
import { api } from './api';
import { AudioPlayerBar } from './components/AudioPlayerBar';
import { CastStudio } from './components/CastStudio';
import { OneClickModal } from './components/OneClickModal';
import { ProjectLibrary } from './components/ProjectLibrary';
import { ScriptWorkbench } from './components/ScriptWorkbench';
import { SettingsModal } from './components/SettingsModal';
import { SynthExport } from './components/SynthExport';
import type {
  AppSettings,
  Chapter,
  Character,
  JobStatus,
  PlayTrack,
  PrebuiltVoice,
  Project,
  SourceFile,
} from './types';

type StepTab = 'library' | 'cast' | 'script' | 'export';

const STEPS: { id: StepTab; label: string; icon: React.ReactNode }[] = [
  { id: 'library', label: '1. 书籍导入', icon: <BookOpen className="h-4 w-4" /> },
  { id: 'cast', label: '2. 剧情与演员表', icon: <Sparkles className="h-4 w-4" /> },
  { id: 'script', label: '3. 剧本导演精修', icon: <Clapperboard className="h-4 w-4" /> },
  { id: 'export', label: '4. 合成与导出', icon: <Headphones className="h-4 w-4" /> },
];

export function App() {
  const [step, setStep] = useState<StepTab>('library');
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [oneClickOpen, setOneClickOpen] = useState(false);
  const [settings, setSettings] = useState<AppSettings>({
    llm_base_url: '',
    llm_api_key: '',
    llm_model: '',
    llm_concurrency: '4',
    llm_json_mode: 'auto',
    llm_analyze_chunk_chars: '25000',
    llm_direct_chunk_chars: '5000',
    llm_max_tokens: '16384',
    llm_timeout_seconds: '300',
    gemini_api_key: '',
    gemini_tts_model: 'gemini-3.8-flash-tts',
    gemini_tts_concurrency: '4',
    gemini_language_code: 'zh-CN',
    gemini_base_url: '',
    tts_provider: 'drama3',
    tts_openai_base_url: 'https://api.openai.com/v1',
    tts_openai_api_key: '',
    tts_openai_model: 'gemini-3.8-flash-tts',
    tts_openai_endpoint: 'speech',
    tts_openai_response_format: 'wav',
    tts_openai_send_instructions: 'true',
    tts_openai_keep_inline_tags: 'true',
    tts_openai_voices: '',
  });
  const [prebuiltVoices, setPrebuiltVoices] = useState<PrebuiltVoice[]>([]);
  const [openaiVoices, setOpenaiVoices] = useState<PrebuiltVoice[]>([]);
  const [drama3Voices, setDrama3Voices] = useState<{ id: string; name: string; gender?: 'male' | 'female' | 'neutral' }[]>([]);
  const [indexttsVoices, setIndexttsVoices] = useState<{ id: string; name: string; gender?: 'male' | 'female' | 'neutral' }[]>([]);

  const [projects, setProjects] = useState<Project[]>([]);
  const [currentProjectId, setCurrentProjectId] = useState<string | null>(null);
  const [currentProject, setCurrentProject] = useState<Project | null>(null);
  const [sourceFiles, setSourceFiles] = useState<SourceFile[]>([]);
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [characters, setCharacters] = useState<Character[]>([]);

  const [activeJob, setActiveJob] = useState<JobStatus | null>(null);
  const [jobLogs, setJobLogs] = useState<{ time: string; message: string }[]>([]);
  const [jobLogOpen, setJobLogOpen] = useState(false);
  const unsubRef = useRef<(() => void) | null>(null);
  const activeJobIdRef = useRef<string | null>(null);
  const lastLiveRefreshRef = useRef<number>(0);
  const currentProjectIdRef = useRef<string | null>(null);
  const projectLoadSeqRef = useRef<number>(0);

  const [playlist, setPlaylist] = useState<PlayTrack[]>([]);
  const [playIndex, setPlayIndex] = useState(0);

  const loadSettings = useCallback(async () => {
    try {
      const res = await api.getSettings();
      setSettings(res.settings);
      setPrebuiltVoices(res.prebuilt_voices);
      setOpenaiVoices(res.openai_voices || []);
      setDrama3Voices(res.drama3_voices || []);
      setIndexttsVoices(res.indextts_voices || []);
    } catch {
      // ignore
    }
  }, []);

  const loadProjects = useCallback(async () => {
    const res = await api.listProjects();
    setProjects(res.projects);
    setCurrentProjectId((prev) => {
      if (prev && res.projects.some((p) => p.id === prev)) return prev;
      return res.projects[0]?.id || null;
    });
  }, []);

  const loadCurrentProject = useCallback(async (pid: string | null) => {
    const seq = ++projectLoadSeqRef.current;
    if (!pid) {
      setCurrentProject(null);
      setSourceFiles([]);
      setChapters([]);
      setCharacters([]);
      return;
    }
    try {
      const [projRes, charRes] = await Promise.all([api.getProject(pid), api.listCharacters(pid)]);
      if (seq !== projectLoadSeqRef.current || currentProjectIdRef.current !== pid) {
        return;
      }
      setCurrentProject(projRes.project);
      setSourceFiles(projRes.source_files);
      setChapters(projRes.chapters);
      setCharacters(charRes.characters);
    } catch {
      if (seq !== projectLoadSeqRef.current) return;
      setCurrentProject(null);
      setSourceFiles([]);
      setChapters([]);
      setCharacters([]);
      await loadProjects();
    }
  }, [loadProjects]);

  useEffect(() => {
    loadSettings();
    loadProjects();
    return () => {
      unsubRef.current?.();
    };
  }, [loadSettings, loadProjects]);

  useEffect(() => {
    currentProjectIdRef.current = currentProjectId;
    loadCurrentProject(currentProjectId);
  }, [currentProjectId, loadCurrentProject]);

  const appendJobLog = (msg: string) => {
    const clean = (msg || '').trim();
    if (!clean) return;
    const now = new Date();
    const ts = `${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}:${String(
      now.getSeconds()
    ).padStart(2, '0')}`;
    setJobLogs((prev) => {
      if (prev.length > 0 && prev[prev.length - 1].message === clean) return prev;
      const next = [...prev, { time: ts, message: clean }];
      return next.length > 30 ? next.slice(-30) : next;
    });
  };

  const handleTrackJob = useCallback((job: JobStatus, onDone?: (finalJob: JobStatus) => void) => {
    unsubRef.current?.();
    activeJobIdRef.current = job.id;
    setActiveJob(job);
    setJobLogs([]);
    appendJobLog(job.message);
    if (job.job_type === 'one_click') {
      setJobLogOpen(true);
    }
    lastLiveRefreshRef.current = Date.now();
    const targetPid = job.project_id || currentProjectIdRef.current;
    unsubRef.current = api.subscribeJob(
      job.id,
      (j) => {
        setActiveJob(j);
        appendJobLog(j.message);
        const now = Date.now();
        if (
          j.status === 'running' &&
          targetPid &&
          currentProjectIdRef.current === targetPid &&
          now - lastLiveRefreshRef.current >= 3000
        ) {
          lastLiveRefreshRef.current = now;
          loadCurrentProject(targetPid);
        }
      },
      (finalJob) => {
        activeJobIdRef.current = null;
        setActiveJob(finalJob);
        appendJobLog(finalJob.message);
        onDone?.(finalJob);
        if (finalJob.status === 'failed' && finalJob.error) {
          alert(`任务执行出错：${finalJob.error}`);
        }
      }
    );
  }, [loadCurrentProject]);

  useEffect(() => {
    if (!currentProjectId) {
      unsubRef.current?.();
      activeJobIdRef.current = null;
      setActiveJob(null);
      setJobLogs([]);
      setJobLogOpen(false);
      return;
    }
    setActiveJob((prev) => {
      if (prev && prev.project_id !== currentProjectId && prev.status !== 'running') {
        setJobLogs([]);
        setJobLogOpen(false);
        return null;
      }
      return prev;
    });
    let cancelled = false;
    api.listJobs(currentProjectId).then((res) => {
      if (cancelled) return;
      const running = (res.jobs || []).find((j) => j.status === 'running');
      if (running && activeJobIdRef.current !== running.id) {
        handleTrackJob(running, () => loadCurrentProject(currentProjectId));
      }
    }).catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [currentProjectId, handleTrackJob, loadCurrentProject]);

  const handlePlayAudio = (track: PlayTrack) => {
    setPlaylist([track]);
    setPlayIndex(0);
  };

  const handlePlayPlaylist = (tracks: PlayTrack[]) => {
    setPlaylist(tracks);
    setPlayIndex(0);
  };

  const ttsKeyReady =
    settings.tts_provider === 'drama3'
      ? Boolean(settings.drama3_base_url || 'http://127.0.0.1:8879')
      : settings.tts_provider === 'openai_compatible'
      ? Boolean(settings.tts_openai_api_key)
      : settings.tts_provider === 'gemini_relay'
      ? Boolean(settings.gemini_api_key || settings.tts_openai_api_key)
      : Boolean(settings.gemini_api_key);
  const keysReady = Boolean(settings.llm_api_key && ttsKeyReady);

  const handleOneClickGenerate = () => {
    if (!currentProject) return;
    if (!keysReady) {
      alert('请先在右上角「设置」中配置好 LLM 与 TTS 接口参数。');
      setSettingsOpen(true);
      return;
    }
    setOneClickOpen(true);
  };

  const handleStartOneClick = async (opts: {
    chapter_ids?: string[];
    formats: string[];
    enable_review?: boolean;
  }) => {
    if (!currentProject) return;
    const jobProjectId = currentProject.id;
    try {
      const res = await api.oneClickGenerate(jobProjectId, opts);
      setOneClickOpen(false);
      handleTrackJob(res.job, async (finalJob) => {
        if (currentProjectIdRef.current === jobProjectId) {
          await loadCurrentProject(jobProjectId);
          if (finalJob.status === 'completed') {
            setStep('export');
          }
        }
      });
    } catch (e: unknown) {
      alert((e as Error).message);
    }
  };
  const customVoicePool = (settings.tts_openai_voices || '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);

  const ttsProviderLabel =
    settings.tts_provider === 'drama3'
      ? 'Drama 3'
      : settings.tts_provider === 'openai_compatible'
      ? 'IndexTTS 2.5'
      : settings.tts_provider === 'gemini_relay'
      ? 'Gemini Relay'
      : 'Gemini TTS';

  const totalLineCount = chapters.reduce((acc, c) => acc + c.line_count, 0);
  const doneLineCount = chapters.reduce((acc, c) => acc + c.done_line_count, 0);
  const directedChapterCount = chapters.filter((c) => c.script_status === 'done' && c.line_count > 0).length;
  const stepBadges: Record<StepTab, string> = {
    library: projects.length > 0 ? `${projects.length}` : '',
    cast: currentProject && characters.length > 0 ? `${characters.length}` : '',
    script: currentProject && chapters.length > 0 ? `${directedChapterCount}/${chapters.length}` : '',
    export: currentProject && totalLineCount > 0 ? `${doneLineCount}/${totalLineCount}` : '',
  };
  const activeStepMeta = STEPS.find((s) => s.id === step) || STEPS[0];

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-stone-100/80 text-stone-900 select-none">
      {/* 左侧桌面工作台导航栏 */}
      <aside
        className={`flex shrink-0 flex-col border-r border-stone-200 bg-white transition-all duration-200 ${
          sidebarCollapsed ? 'w-16' : 'w-56'
        }`}
      >
        {/* 品牌与折叠按钮 */}
        <div className="flex h-12 shrink-0 items-center justify-between border-b border-stone-200 px-3">
          <div className="flex min-w-0 items-center gap-2.5">
            <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-amber-600 text-sm font-bold text-white shadow-2xs">
              墨
            </div>
            {!sidebarCollapsed && (
              <div className="min-w-0">
                <div className="truncate text-sm font-bold tracking-tight text-stone-900">墨声工坊</div>
                <div className="truncate text-[10px] text-stone-400">InkVoice Desktop</div>
              </div>
            )}
          </div>
          <button
            type="button"
            onClick={() => setSidebarCollapsed((v) => !v)}
            className="rounded-lg p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700"
            title={sidebarCollapsed ? '展开侧边栏' : '收起侧边栏'}
          >
            {sidebarCollapsed ? <PanelLeftOpen className="h-4 w-4" /> : <PanelLeftClose className="h-4 w-4" />}
          </button>
        </div>

        {/* 全局快速切换作品 */}
        {!sidebarCollapsed && (
          <div className="border-b border-stone-200/80 px-3 py-2.5">
            <div className="mb-1 flex items-center gap-1 text-[10px] font-medium uppercase tracking-wider text-stone-400">
              <FolderKanban className="h-3 w-3" />
              当前作品
            </div>
            {projects.length > 0 ? (
              <select
                value={currentProjectId || ''}
                onChange={(e) => setCurrentProjectId(e.target.value || null)}
                className="w-full rounded-lg border border-stone-200 bg-stone-50 px-2 py-1.5 text-xs font-medium text-stone-800 focus:border-amber-500 focus:bg-white focus:outline-none"
                title={currentProject?.title || '选择作品'}
              >
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.title}（{p.chapter_count}章）
                  </option>
                ))}
              </select>
            ) : (
              <div className="rounded-lg border border-dashed border-stone-200 px-2 py-1.5 text-[11px] text-stone-400">
                暂无项目
              </div>
            )}
          </div>
        )}

        {/* 垂直工作区导航 */}
        <nav className="flex-1 space-y-1 overflow-y-auto px-2 py-3">
          {STEPS.map((s) => {
            const disabled = s.id !== 'library' && !currentProject;
            const active = step === s.id;
            const badge = stepBadges[s.id];
            return (
              <button
                key={s.id}
                type="button"
                disabled={disabled}
                onClick={() => setStep(s.id)}
                title={s.label}
                className={`flex w-full items-center justify-between rounded-xl px-2.5 py-2 text-xs font-medium transition ${
                  active
                    ? 'bg-amber-50 text-amber-900 shadow-2xs ring-1 ring-amber-200/80'
                    : 'text-stone-600 hover:bg-stone-100 hover:text-stone-900 disabled:opacity-40'
                }`}
              >
                <span className="flex min-w-0 items-center gap-2.5">
                  <span className={active ? 'text-amber-600' : 'text-stone-500'}>{s.icon}</span>
                  {!sidebarCollapsed && <span className="truncate">{s.label}</span>}
                </span>
                {!sidebarCollapsed && badge && (
                  <span
                    className={`ml-1.5 shrink-0 rounded-md px-1.5 py-0.5 font-mono text-[10px] ${
                      active ? 'bg-amber-200/70 text-amber-900' : 'bg-stone-100 text-stone-500'
                    }`}
                  >
                    {badge}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        {/* 底部引擎状态与设置 */}
        <div className="shrink-0 space-y-1.5 border-t border-stone-200 p-2.5">
          {!sidebarCollapsed && (
            <div className="flex items-center justify-between rounded-lg bg-stone-50 px-2.5 py-1.5 text-[11px] text-stone-600">
              <span className="flex items-center gap-1.5 truncate">
                <span
                  className={`h-2 w-2 shrink-0 rounded-full ${keysReady ? 'bg-emerald-500' : 'bg-amber-500'}`}
                />
                <span className="truncate font-medium">{ttsProviderLabel}</span>
              </span>
              <span className="text-[10px] text-stone-400">{keysReady ? '就绪' : '待配置'}</span>
            </div>
          )}
          <button
            type="button"
            onClick={() => setSettingsOpen(true)}
            title="接口与引擎设置"
            className="flex w-full items-center justify-center gap-2 rounded-xl border border-stone-200 bg-white px-2.5 py-2 text-xs font-medium text-stone-700 hover:bg-stone-50"
          >
            {sidebarCollapsed && (
              <span className={`h-2 w-2 shrink-0 rounded-full ${keysReady ? 'bg-emerald-500' : 'bg-amber-500'}`} />
            )}
            <Settings className="h-4 w-4 shrink-0" />
            {!sidebarCollapsed && <span>接口与设置</span>}
          </button>
        </div>
      </aside>

      {/* 右侧主工作区 */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        {/* 顶部紧凑桌面工具栏 */}
        <header className="flex h-12 shrink-0 items-center justify-between gap-4 border-b border-stone-200 bg-white px-5">
          <div className="flex min-w-0 items-center gap-3">
            <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-stone-900">
              <span className="text-amber-600">{activeStepMeta.icon}</span>
              {activeStepMeta.label}
            </span>
            {currentProject && (
              <span className="hidden truncate rounded-lg bg-stone-100 px-2.5 py-0.5 text-xs text-stone-600 sm:inline-block">
                《{currentProject.title}》 · {chapters.length} 章 · {(currentProject.total_chars / 10000).toFixed(1)} 万字
              </span>
            )}
          </div>

          <div className="flex items-center gap-2">
            {currentProject && chapters.length > 0 && (
              <button
                onClick={handleOneClickGenerate}
                disabled={activeJob?.status === 'running'}
                className="inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-amber-600 to-orange-600 px-3.5 py-1.5 text-xs font-semibold text-white shadow-xs transition hover:from-amber-700 hover:to-orange-700 disabled:opacity-50"
                title="自动完成：分析选角 → 分配音色 → 剧本编排 → 语音合成 → 导出成品"
              >
                <Rocket className="h-3.5 w-3.5" />
                一键生成
              </button>
            )}
          </div>
        </header>

        {/* 后台任务实时进度条 */}
        {activeJob && (() => {
          const isOneClick = activeJob.job_type === 'one_click';
          const pctNum =
            activeJob.total > 0 ? Math.min(100, (activeJob.progress / activeJob.total) * 100) : 0;
          const pctText = isOneClick ? `${pctNum.toFixed(1)}%` : `${Math.round(pctNum)}%`;
          const oneClickStages = [
            { idx: 0, label: '1. 分析选角', end: 180 },
            { idx: 1, label: '2. 剧本编排', end: 350 },
            { idx: 2, label: '3. 语音合成', end: 920 },
            { idx: 3, label: '4. 导出成品', end: 1000 },
          ];
          const activeStageIdx =
            activeJob.status === 'completed'
              ? 4
              : activeJob.progress < 180
              ? 0
              : activeJob.progress < 350
              ? 1
              : activeJob.progress < 920
              ? 2
              : 3;

          return (
            <div className="shrink-0 border-b border-stone-200 bg-amber-50/95 px-5 py-2">
              <div className="space-y-1.5 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="flex min-w-0 flex-1 items-center gap-2.5">
                    {activeJob.status === 'running' ? (
                      <Loader2 className="h-4 w-4 shrink-0 animate-spin text-amber-600" />
                    ) : activeJob.status === 'completed' ? (
                      <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
                    ) : null}
                    <span className="truncate font-medium text-stone-800" title={activeJob.message}>
                      {activeJob.message}
                    </span>
                    {activeJob.total > 0 && (
                      <span className="shrink-0 font-mono text-stone-600">
                        {isOneClick ? pctText : `(${activeJob.progress}/${activeJob.total})`}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-2.5">
                    {activeJob.total > 0 && (
                      <div className="h-2 w-40 overflow-hidden rounded-full bg-stone-200">
                        <div
                          className={`h-full transition-all duration-300 ${
                            activeJob.status === 'failed'
                              ? 'bg-rose-500'
                              : activeJob.status === 'completed'
                              ? 'bg-emerald-500'
                              : 'bg-amber-600'
                          }`}
                          style={{ width: `${Math.min(100, Math.round(pctNum))}%` }}
                        />
                      </div>
                    )}
                    {jobLogs.length > 0 && (
                      <button
                        type="button"
                        onClick={() => setJobLogOpen((v) => !v)}
                        className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-stone-600 hover:bg-amber-100/80"
                      >
                        实时动态 ({jobLogs.length})
                        {jobLogOpen ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                      </button>
                    )}
                    {activeJob.status === 'running' ? (
                      <button
                        onClick={() => api.cancelJob(activeJob.id)}
                        className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-rose-600 hover:bg-rose-100"
                      >
                        <XCircle className="h-3.5 w-3.5" />
                        取消
                      </button>
                    ) : (
                      <button
                        onClick={() => {
                          setActiveJob(null);
                          setJobLogs([]);
                          setJobLogOpen(false);
                        }}
                        className="text-stone-400 hover:text-stone-700"
                      >
                        收起
                      </button>
                    )}
                  </div>
                </div>

                {isOneClick && (
                  <div className="flex flex-wrap items-center gap-2">
                    {oneClickStages.map((st) => {
                      const inParallel =
                        activeJob.status === 'running' &&
                        activeJob.progress >= 180 &&
                        activeJob.progress < 920;
                      const done = inParallel ? st.idx < 1 : activeStageIdx > st.idx;
                      const current = inParallel
                        ? st.idx === 1 || st.idx === 2
                        : activeStageIdx === st.idx && activeJob.status === 'running';
                      return (
                        <span
                          key={st.idx}
                          className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                            done
                              ? 'bg-emerald-100 text-emerald-800'
                              : current
                              ? 'bg-amber-600 text-white shadow-2xs'
                              : 'bg-stone-200/70 text-stone-500'
                          }`}
                        >
                          {done && <CheckCircle2 className="h-3 w-3" />}
                          {current && <Loader2 className="h-3 w-3 animate-spin" />}
                          {st.label}
                        </span>
                      );
                    })}
                  </div>
                )}

                {jobLogOpen && jobLogs.length > 0 && (
                  <div className="max-h-24 overflow-y-auto rounded-lg border border-amber-200/70 bg-white/80 px-3 py-1.5 font-mono text-[11px] text-stone-600">
                    {[...jobLogs].reverse().map((item, idx) => (
                      <div key={`${item.time}-${idx}`} className="truncate py-0.5">
                        <span className="mr-2 text-stone-400">[{item.time}]</span>
                        <span>{item.message}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          );
        })()}

        {/* 主内容独立滚动区（全宽铺满桌面窗口） */}
        <main className="flex-1 overflow-y-auto px-5 py-4 select-text">
          <div className="w-full">
            {step === 'library' && (
              <ProjectLibrary
                projects={projects}
                currentProject={currentProject}
                sourceFiles={sourceFiles}
                chapters={chapters}
                onSelectProject={(pid) => setCurrentProjectId(pid)}
                onRefreshProjects={loadProjects}
                onRefreshCurrent={(pid) => loadCurrentProject(pid ?? currentProjectId)}
                onGoNextStep={() => setStep('cast')}
              />
            )}

            {step === 'cast' && currentProject && (
              <CastStudio
                key={currentProject.id}
                project={currentProject}
                chapters={chapters}
                characters={characters}
                prebuiltVoices={prebuiltVoices}
                openaiVoices={openaiVoices}
                drama3Voices={drama3Voices}
                indexttsVoices={indexttsVoices}
                ttsProvider={settings.tts_provider || 'gemini_native'}
                customVoicePool={customVoicePool}
                onRefreshAll={() => loadCurrentProject(currentProject.id)}
                onTrackJob={handleTrackJob}
                onPlayAudio={handlePlayAudio}
                onGoNextStep={() => setStep('script')}
              />
            )}

            {step === 'script' && currentProject && (
              <ScriptWorkbench
                key={currentProject.id}
                project={currentProject}
                chapters={chapters}
                characters={characters}
                onRefreshAll={() => loadCurrentProject(currentProject.id)}
                onTrackJob={handleTrackJob}
                onPlayAudio={handlePlayAudio}
                onPlayPlaylist={handlePlayPlaylist}
                onGoNextStep={() => setStep('export')}
              />
            )}

            {step === 'export' && currentProject && (
              <SynthExport
                key={currentProject.id}
                project={currentProject}
                chapters={chapters}
                onRefreshAll={() => loadCurrentProject(currentProject.id)}
                onTrackJob={handleTrackJob}
              />
            )}
          </div>
        </main>

        {/* 底部停靠式桌面播放栏 */}
        <AudioPlayerBar
          playlist={playlist}
          currentIndex={playIndex}
          onNext={() => {
            if (playIndex < playlist.length - 1) {
              setPlayIndex((i) => i + 1);
            }
          }}
          onClose={() => setPlaylist([])}
        />
      </div>

      <SettingsModal
        open={settingsOpen}
        settings={settings}
        onClose={() => setSettingsOpen(false)}
        onSaved={(next) => setSettings(next)}
      />

      <OneClickModal
        open={oneClickOpen}
        projectTitle={currentProject?.title || ''}
        chapters={chapters}
        onClose={() => setOneClickOpen(false)}
        onStart={handleStartOneClick}
      />
    </div>
  );
}

export default App;
