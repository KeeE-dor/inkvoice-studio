export interface AppSettings {
  llm_base_url: string;
  llm_api_key: string;
  llm_model: string;
  llm_concurrency: string;
  llm_json_mode: string;
  llm_analyze_chunk_chars: string;
  llm_direct_chunk_chars: string;
  llm_max_tokens: string;
  llm_timeout_seconds: string;
  llm_model_fallback?: string;
  llm_fallback_mode?: 'sequential' | 'round_robin' | string;
  llm_max_retries?: string;
  gemini_api_key: string;
  gemini_tts_model: string;
  gemini_tts_concurrency: string;
  gemini_language_code: string;
  gemini_base_url: string;
  tts_provider: 'gemini_native' | 'openai_compatible' | string;
  tts_openai_base_url: string;
  tts_openai_api_key: string;
  tts_openai_model: string;
  tts_openai_endpoint: 'speech' | 'chat_audio' | string;
  tts_openai_response_format: 'wav' | 'mp3' | 'pcm' | string;
  tts_openai_send_instructions: string;
  tts_openai_keep_inline_tags: string;
  tts_openai_voices: string;
  tts_multi_speaker?: string;
  drama3_multi_speaker?: string;
  drama3_base_url?: string;
  emotion_intensity_enabled?: string;
  thought_sfx_enabled?: string;
  voice_qc_enabled?: string;
  voice_qc_threshold?: string;
  voice_qc_max_retries?: string;
}

export interface PrebuiltVoice {
  id: string;
  name: string;
  gender: 'male' | 'female' | 'neutral';
  style: string;
  desc: string;
}

export interface CustomVoice {
  id: string;
  display_name: string;
  type: string;
  gender: string;
  language_code: string;
  description: string;
}

export interface Project {
  id: string;
  title: string;
  author: string;
  description: string;
  cover_path: string;
  genre: string;
  narrator_pov: string;
  created_at: string;
  updated_at: string;
  file_count: number;
  chapter_count: number;
  total_chars: number;
  character_count: number;
}

export interface SourceFile {
  id: string;
  project_id: string;
  filename: string;
  file_type: string;
  file_path: string;
  sort_order: number;
  char_count: number;
  chapter_count: number;
  created_at: string;
}

export interface Chapter {
  id: string;
  project_id: string;
  source_file_id: string;
  volume_title: string;
  chapter_index: number;
  title: string;
  raw_text?: string;
  char_count: number;
  synopsis: string;
  scene_mood: string;
  analysis_status: 'pending' | 'done';
  script_status: 'pending' | 'done';
  synth_status: 'pending' | 'partial' | 'done' | 'error';
  line_count: number;
  done_line_count: number;
  warning_count: number;
}

export interface Character {
  id: string;
  project_id: string;
  canonical_name: string;
  aliases: string[];
  role_tier: 'narrator' | 'major' | 'supporting' | 'minor';
  gender: 'male' | 'female' | 'neutral';
  age_group: string;
  personality: string;
  vocal_clues: string;
  voice_prompt: string;
  voice_description_zh: string;
  voice_source: 'voice_design' | 'prebuilt' | 'archetype';
  voice_id: string;
  sample_audio_path: string;
  line_count: number;
  created_at: string;
}

export interface ScriptLine {
  id: string;
  chapter_id: string;
  project_id: string;
  line_index: number;
  speaker_name: string;
  character_id: string | null;
  source_text: string;
  tts_text: string;
  emotion_zh: string;
  style: string;
  emotion_intensity?: number;
  is_thought?: number | boolean;
  pause_after_ms: number;
  audio_path: string;
  duration_ms: number;
  synth_status: 'pending' | 'done' | 'error';
  qc_warning: string;
  voice_id?: string;
  voice_source?: string;
  role_tier?: string;
}

export interface JobStatus {
  id: string;
  project_id: string;
  job_type: string;
  status: 'running' | 'completed' | 'failed' | 'cancelled';
  progress: number;
  total: number;
  message: string;
  error: string;
}

export interface ExportFile {
  filename: string;
  ext: string;
  size_bytes: number;
  download_url: string;
}

export interface PlayTrack {
  title: string;
  subtitle?: string;
  url: string;
}
