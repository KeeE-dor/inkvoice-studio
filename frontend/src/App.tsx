import React, { useCallback, useEffect, useRef, useState } from 'react';
import { BookOpen, Clapperboard, Headphones, Loader2, Rocket, Settings, Sparkles, XCircle } from 'lucide-react';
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
  const [drama3Voices, setDrama3Voices] = useState<{ id: string; name: string }[]>([]);

  const [projects, setProjects] = useState<Project[]>([]);
  const [currentProjectId, setCurrentProjectId] = useState<string | null>(null);
  const [currentProject, setCurrentProject] = useState<Project | null>(null);
  const [sourceFiles, setSourceFiles] = useState<SourceFile[]>([]);
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [characters, setCharacters] = useState<Character[]>([]);

  const [activeJob, setActiveJob] = useState<JobStatus | null>(null);
  const unsubRef = useRef<(() => void) | null>(null);

  const [playlist, setPlaylist] = useState<PlayTrack[]>([]);
  const [playIndex, setPlayIndex] = useState(0);

  const loadSettings = useCallback(async () => {
    try {
      const res = await api.getSettings();
      setSettings(res.settings);
      setPrebuiltVoices(res.prebuilt_voices);
      setOpenaiVoices(res.openai_voices || []);
      setDrama3Voices(res.drama3_voices || []);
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
    if (!pid) {
      setCurrentProject(null);
      setSourceFiles([]);
      setChapters([]);
      setCharacters([]);
      return;
    }
    try {
      const [projRes, charRes] = await Promise.all([api.getProject(pid), api.listCharacters(pid)]);
      setCurrentProject(projRes.project);
      setSourceFiles(projRes.source_files);
      setChapters(projRes.chapters);
      setCharacters(charRes.characters);
    } catch {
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
    loadCurrentProject(currentProjectId);
  }, [currentProjectId, loadCurrentProject]);

  const handleTrackJob = (job: JobStatus, onDone?: () => void) => {
    unsubRef.current?.();
    setActiveJob(job);
    unsubRef.current = api.subscribeJob(
      job.id,
      (j) => setActiveJob(j),
      (finalJob) => {
        setActiveJob(finalJob);
        onDone?.();
        if (finalJob.status === 'failed' && finalJob.error) {
          alert(`任务执行出错：${finalJob.error}`);
        }
      }
    );
  };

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

  const handleStartOneClick = async (opts: { chapter_ids?: string[]; formats: string[] }) => {
    if (!currentProject) return;
    try {
      const res = await api.oneClickGenerate(currentProject.id, opts);
      setOneClickOpen(false);
      handleTrackJob(res.job, async () => {
        await loadCurrentProject(currentProject.id);
        setStep('export');
      });
    } catch (e: unknown) {
      alert((e as Error).message);
    }
  };
  const customVoicePool = (settings.tts_openai_voices || '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);

  return (
    <div className="min-h-screen bg-stone-50 pb-24">
      {/* 顶部栏 */}
      <header className="sticky top-0 z-30 border-b border-stone-200 bg-white/90 backdrop-blur-md">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-3.5">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-amber-600 text-base font-bold text-white shadow-xs">
              墨
            </div>
            <div>
              <h1 className="text-base font-bold tracking-tight text-stone-900">
                墨声工坊 <span className="text-xs font-normal text-stone-400">InkVoice Studio</span>
              </h1>
              <p className="text-[11px] text-stone-500">
                {currentProject ? `当前作品：《${currentProject.title}》` : '中文小说多角色 AI 有声书工作台'}
              </p>
            </div>
          </div>

          {/* 步骤导航 */}
          <nav className="flex items-center gap-1 rounded-xl bg-stone-100 p-1">
            {STEPS.map((s) => {
              const disabled = s.id !== 'library' && !currentProject;
              const active = step === s.id;
              return (
                <button
                  key={s.id}
                  disabled={disabled}
                  onClick={() => setStep(s.id)}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                    active
                      ? 'bg-white text-stone-900 shadow-2xs'
                      : 'text-stone-600 hover:text-stone-900 disabled:opacity-40'
                  }`}
                >
                  {s.icon}
                  {s.label}
                </button>
              );
            })}
          </nav>

          {/* 右侧操作按钮 */}
          <div className="flex items-center gap-2">
            {currentProject && chapters.length > 0 && (
              <button
                onClick={handleOneClickGenerate}
                disabled={activeJob?.status === 'running'}
                className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-amber-600 to-orange-600 px-3.5 py-2 text-xs font-semibold text-white shadow-xs transition hover:from-amber-700 hover:to-orange-700 disabled:opacity-50"
                title="自动完成：分析选角 → 分配音色 → 剧本编排 → 语音合成 → 导出成品"
              >
                <Rocket className="h-3.5 w-3.5" />
                一键生成
              </button>
            )}
            <button
              onClick={() => setSettingsOpen(true)}
              className="inline-flex items-center gap-2 rounded-xl border border-stone-200 bg-white px-3.5 py-2 text-xs font-medium text-stone-700 hover:bg-stone-50"
            >
              <span
                className={`h-2 w-2 rounded-full ${keysReady ? 'bg-emerald-500' : 'bg-amber-500'}`}
                title={keysReady ? 'API 已配置' : '请完善 LLM 与 TTS 配置'}
              />
              <Settings className="h-4 w-4" />
              设置
            </button>
          </div>
        </div>

        {/* 后台任务实时进度条 */}
        {activeJob && (
          <div className="border-t border-stone-100 bg-amber-50/80 px-6 py-2">
            <div className="mx-auto flex max-w-7xl items-center justify-between gap-4 text-xs">
              <div className="flex min-w-0 flex-1 items-center gap-2.5">
                {activeJob.status === 'running' && <Loader2 className="h-4 w-4 shrink-0 animate-spin text-amber-600" />}
                <span className="truncate font-medium text-stone-800">{activeJob.message}</span>
                {activeJob.total > 0 && (
                  <span className="shrink-0 font-mono text-stone-500">
                    ({activeJob.progress}/{activeJob.total})
                  </span>
                )}
              </div>
              <div className="flex items-center gap-3">
                {activeJob.total > 0 && (
                  <div className="h-1.5 w-36 overflow-hidden rounded-full bg-stone-200">
                    <div
                      className={`h-full transition-all ${
                        activeJob.status === 'failed'
                          ? 'bg-rose-500'
                          : activeJob.status === 'completed'
                          ? 'bg-emerald-500'
                          : 'bg-amber-600'
                      }`}
                      style={{
                        width: `${Math.min(100, Math.round((activeJob.progress / activeJob.total) * 100))}%`,
                      }}
                    />
                  </div>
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
                    onClick={() => setActiveJob(null)}
                    className="text-stone-400 hover:text-stone-700"
                  >
                    收起
                  </button>
                )}
              </div>
            </div>
          </div>
        )}
      </header>

      {/* 主工作区 */}
      <main className="mx-auto max-w-7xl px-6 py-6">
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
            project={currentProject}
            chapters={chapters}
            characters={characters}
            prebuiltVoices={prebuiltVoices}
            openaiVoices={openaiVoices}
            drama3Voices={drama3Voices}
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
            project={currentProject}
            chapters={chapters}
            onRefreshAll={() => loadCurrentProject(currentProject.id)}
            onTrackJob={handleTrackJob}
          />
        )}
      </main>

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
  );
}

export default App;
