import type {
  AppSettings,
  Chapter,
  Character,
  CustomVoice,
  ExportFile,
  JobStatus,
  PrebuiltVoice,
  Project,
  ScriptLine,
  SourceFile,
} from './types';

async function requestJSON<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers || {}),
    },
    ...init,
  });
  if (!res.ok) {
    let msg = `请求失败 (${res.status})`;
    const rawText = await res.text().catch(() => '');
    if (rawText) {
      try {
        const err = JSON.parse(rawText);
        msg = err.detail || err.message || msg;
      } catch {
        msg = rawText.slice(0, 300);
      }
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export const api = {
  // Settings & Voices
  getSettings: () =>
    requestJSON<{
      settings: AppSettings;
      prebuilt_voices: PrebuiltVoice[];
      openai_voices: PrebuiltVoice[];
      drama3_voices?: { id: string; name: string; gender?: 'male' | 'female' | 'neutral' }[];
      indextts_voices?: { id: string; name: string; gender?: 'male' | 'female' | 'neutral' }[];
      allowed_inline_tags: string[];
      custom_voice_quota: number;
    }>('/api/settings'),

  updateSettings: (settings: Partial<AppSettings>) =>
    requestJSON<{ settings: AppSettings }>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify(settings),
    }),

  testLLM: (settings: Partial<AppSettings>) =>
    requestJSON<{ ok: boolean; model: string; latency_ms: number }>('/api/settings/test-llm', {
      method: 'POST',
      body: JSON.stringify(settings),
    }),

  testTTS: (settings: Partial<AppSettings>) =>
    requestJSON<{
      ok: boolean;
      provider?: string;
      model: string;
      latency_ms: number;
      custom_voice_count?: number;
      custom_voice_quota?: number;
      bytes?: number;
    }>('/api/settings/test-tts', {
      method: 'POST',
      body: JSON.stringify(settings),
    }),

  listAvailableModels: (target: 'llm' | 'tts', settings: Partial<AppSettings>) =>
    requestJSON<{ ok: boolean; target: string; models: string[]; count: number }>(
      `/api/settings/list-models?target=${target}`,
      {
        method: 'POST',
        body: JSON.stringify(settings),
      }
    ),

  listRemoteVoices: (settings: Partial<AppSettings>) =>
    requestJSON<{ ok: boolean; voices: string[]; count: number }>(
      '/api/settings/list-remote-voices',
      {
        method: 'POST',
        body: JSON.stringify(settings),
      }
    ),

  listVoices: () =>
    requestJSON<{
      custom_voices: CustomVoice[];
      custom_count: number;
      custom_quota: number;
      prebuilt_voices: PrebuiltVoice[];
      error: string;
    }>('/api/voices'),

  deleteVoice: (voiceId: string) =>
    requestJSON<{ ok: boolean }>(`/api/voices/${encodeURIComponent(voiceId)}`, {
      method: 'DELETE',
    }),

  // Projects & Files
  listProjects: () => requestJSON<{ projects: Project[] }>('/api/projects'),

  createProject: (data: {
    title: string;
    author?: string;
    description?: string;
    genre?: string;
    narrator_pov?: string;
  }) =>
    requestJSON<{ project: Project }>('/api/projects', {
      method: 'POST',
      body: JSON.stringify(data),
    }),

  getProject: (projectId: string) =>
    requestJSON<{ project: Project; source_files: SourceFile[]; chapters: Chapter[] }>(
      `/api/projects/${projectId}`
    ),

  updateProject: (projectId: string, data: Partial<Project>) =>
    requestJSON<{ project: Project }>(`/api/projects/${projectId}`, {
      method: 'PATCH',
      body: JSON.stringify(data),
    }),

  deleteProject: (projectId: string) =>
    requestJSON<{ ok: boolean }>(`/api/projects/${projectId}`, { method: 'DELETE' }),

  uploadFiles: async (projectId: string, files: File[]) => {
    const fd = new FormData();
    for (const f of files) {
      fd.append('files', f);
    }
    const res = await fetch(`/api/projects/${projectId}/files`, {
      method: 'POST',
      body: fd,
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || '上传解析失败');
    }
    return res.json() as Promise<{
      project: Project;
      source_files: SourceFile[];
      chapters: Chapter[];
    }>;
  },

  reorderFiles: (projectId: string, fileIds: string[]) =>
    requestJSON<{ source_files: SourceFile[]; chapters: Chapter[] }>(
      `/api/projects/${projectId}/files/reorder`,
      {
        method: 'PUT',
        body: JSON.stringify({ file_ids: fileIds }),
      }
    ),

  deleteFile: (projectId: string, fileId: string) =>
    requestJSON<{ project: Project; source_files: SourceFile[]; chapters: Chapter[] }>(
      `/api/projects/${projectId}/files/${fileId}`,
      { method: 'DELETE' }
    ),

  getChapter: (chapterId: string) =>
    requestJSON<{ chapter: Chapter }>(`/api/chapters/${chapterId}`),

  // Stage A: Cast & Analysis
  startAnalyze: (projectId: string, force = false, chapterIds?: string[]) =>
    requestJSON<{ job: JobStatus }>(`/api/projects/${projectId}/analyze`, {
      method: 'POST',
      body: JSON.stringify({ force, chapter_ids: chapterIds }),
    }),

  listCharacters: (projectId: string) =>
    requestJSON<{ characters: Character[] }>(`/api/projects/${projectId}/characters`),

  autoAssignVoices: (projectId: string) =>
    requestJSON<{ ok: boolean; updated: number; characters: Character[] }>(
      `/api/projects/${projectId}/auto-assign-voices`,
      { method: 'POST' }
    ),

  createCharacter: (projectId: string, data: Partial<Character>) =>
    requestJSON<{ character: Character }>(`/api/projects/${projectId}/characters`, {
      method: 'POST',
      body: JSON.stringify(data),
    }),

  updateCharacter: (charId: string, data: Partial<Character>) =>
    requestJSON<{ character: Character }>(`/api/characters/${charId}`, {
      method: 'PUT',
      body: JSON.stringify(data),
    }),

  deleteCharacter: (charId: string) =>
    requestJSON<{ ok: boolean }>(`/api/characters/${charId}`, { method: 'DELETE' }),

  mergeCharacters: (projectId: string, targetId: string, sourceIds: string[]) =>
    requestJSON<{ character: Character; characters: Character[] }>(
      `/api/projects/${projectId}/characters/merge`,
      {
        method: 'POST',
        body: JSON.stringify({ target_id: targetId, source_ids: sourceIds }),
      }
    ),

  designVoice: (charId: string, data?: { prompt?: string; gender?: string; display_name?: string }) =>
    requestJSON<{ character: Character }>(`/api/characters/${charId}/design-voice`, {
      method: 'POST',
      body: JSON.stringify(data || {}),
    }),

  auditionCharacter: (charId: string, text: string, style = '') =>
    requestJSON<{ audio_url: string }>(`/api/characters/${charId}/audition`, {
      method: 'POST',
      body: JSON.stringify({ text, style }),
    }),

  designAllVoices: (projectId: string) =>
    requestJSON<{ job: JobStatus }>(`/api/projects/${projectId}/design-all-voices`, {
      method: 'POST',
    }),

  // Stage B: Script Direction
  startDirect: (
    projectId: string,
    opts: { chapter_ids?: string[]; force?: boolean; enable_review?: boolean }
  ) =>
    requestJSON<{ job: JobStatus }>(`/api/projects/${projectId}/direct`, {
      method: 'POST',
      body: JSON.stringify(opts),
    }),

  listLines: (chapterId: string) =>
    requestJSON<{ chapter: Chapter; lines: ScriptLine[] }>(`/api/chapters/${chapterId}/lines`),

  createLine: (chapterId: string, data: Partial<ScriptLine> & { after_line_id?: string | null }) =>
    requestJSON<{ line: ScriptLine }>(`/api/chapters/${chapterId}/lines`, {
      method: 'POST',
      body: JSON.stringify(data),
    }),

  updateLine: (lineId: string, data: Partial<ScriptLine>) =>
    requestJSON<{ line: ScriptLine }>(`/api/lines/${lineId}`, {
      method: 'PUT',
      body: JSON.stringify(data),
    }),

  deleteLine: (lineId: string) =>
    requestJSON<{ ok: boolean }>(`/api/lines/${lineId}`, { method: 'DELETE' }),

  batchDeleteLines: (lineIds: string[]) =>
    requestJSON<{ ok: boolean; deleted: number }>('/api/lines/batch-delete', {
      method: 'POST',
      body: JSON.stringify({ line_ids: lineIds }),
    }),

  splitLine: (lineId: string, splitIndex: number) =>
    requestJSON<{ lines: ScriptLine[] }>(`/api/lines/${lineId}/split`, {
      method: 'POST',
      body: JSON.stringify({ split_index: splitIndex }),
    }),

  mergeLines: (lineIds: string[]) =>
    requestJSON<{ line: ScriptLine }>('/api/lines/merge', {
      method: 'POST',
      body: JSON.stringify({ line_ids: lineIds }),
    }),

  mergeConsecutive: (chapterId: string, maxChars = 400) =>
    requestJSON<{ before: number; after: number; lines: ScriptLine[] }>(
      `/api/chapters/${chapterId}/merge-consecutive?max_chars=${maxChars}`,
      { method: 'POST' }
    ),

  oneClickGenerate: (
    projectId: string,
    opts?: { chapter_ids?: string[]; formats?: string[]; enable_review?: boolean }
  ) =>
    requestJSON<{ job: JobStatus }>(`/api/projects/${projectId}/one-click-generate`, {
      method: 'POST',
      body: JSON.stringify(opts || {}),
    }),

  synthLine: (lineId: string) =>
    requestJSON<{ line: ScriptLine }>(`/api/lines/${lineId}/synthesize`, { method: 'POST' }),

  // Stage C: Synth & Export
  startSynthesize: (
    projectId: string,
    opts: { chapter_ids?: string[]; only_pending_or_warnings?: boolean }
  ) =>
    requestJSON<{ job: JobStatus }>(`/api/projects/${projectId}/synthesize`, {
      method: 'POST',
      body: JSON.stringify(opts),
    }),

  clearChapterAudio: (projectId: string, chapterIds: string[]) =>
    requestJSON<{ cleared: number }>(`/api/projects/${projectId}/audio/clear`, {
      method: 'POST',
      body: JSON.stringify({ chapter_ids: chapterIds }),
    }),

  startExport: (
    projectId: string,
    opts: {
      formats: ('mp3' | 'm4b' | 'lrc' | 'srt')[];
      chapter_ids?: string[];
      bundles?: { name: string; chapter_ids: string[] }[];
      loudnorm?: boolean;
      mp3_bitrate?: string;
      m4b_bitrate?: string;
    }
  ) =>
    requestJSON<{ job: JobStatus }>(`/api/projects/${projectId}/export`, {
      method: 'POST',
      body: JSON.stringify(opts),
    }),

  listExports: (projectId: string) =>
    requestJSON<{ files: ExportFile[]; export_dir?: string }>(`/api/projects/${projectId}/exports`),

  openExportFolder: (projectId: string, filename?: string) =>
    requestJSON<{ ok: boolean; path: string }>(`/api/projects/${projectId}/exports/open`, {
      method: 'POST',
      body: JSON.stringify(filename ? { filename } : {}),
    }),

  listJobs: (projectId?: string) =>
    requestJSON<{ jobs: JobStatus[] }>(
      projectId ? `/api/jobs?project_id=${encodeURIComponent(projectId)}` : '/api/jobs'
    ),

  cancelJob: (jobId: string) =>
    requestJSON<{ job: JobStatus }>(`/api/jobs/${jobId}/cancel`, { method: 'POST' }),

  subscribeJob: (jobId: string, onUpdate: (job: JobStatus) => void, onDone?: (job: JobStatus) => void) => {
    const es = new EventSource(`/api/jobs/${jobId}/events`);
    es.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data) as JobStatus;
        onUpdate(data);
        if (data.status === 'completed' || data.status === 'failed' || data.status === 'cancelled') {
          es.close();
          onDone?.(data);
        }
      } catch {
        // ignore keepalive parse errors
      }
    };
    es.onerror = () => {
      es.close();
    };
    return () => es.close();
  },
};
