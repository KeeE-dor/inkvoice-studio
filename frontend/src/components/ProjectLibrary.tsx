import React, { useState } from 'react';
import {
  ArrowDown,
  ArrowUp,
  BookOpen,
  Eye,
  FileText,
  FolderPlus,
  Loader2,
  Plus,
  Trash2,
  Upload,
} from 'lucide-react';
import { api } from '../api';
import type { Chapter, Project, SourceFile } from '../types';

interface Props {
  projects: Project[];
  currentProject: Project | null;
  sourceFiles: SourceFile[];
  chapters: Chapter[];
  onSelectProject: (projectId: string) => void;
  onRefreshProjects: () => Promise<void>;
  onRefreshCurrent: (projectId?: string) => Promise<void>;
  onGoNextStep: () => void;
}

export const ProjectLibrary: React.FC<Props> = ({
  projects,
  currentProject,
  sourceFiles,
  chapters,
  onSelectProject,
  onRefreshProjects,
  onRefreshCurrent,
  onGoNextStep,
}) => {
  const [creating, setCreating] = useState(false);
  const [title, setTitle] = useState('');
  const [author, setAuthor] = useState('');
  const [uploading, setUploading] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [previewChapter, setPreviewChapter] = useState<Chapter | null>(null);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;
    setCreating(true);
    try {
      const res = await api.createProject({ title: title.trim(), author: author.trim() });
      setTitle('');
      setAuthor('');
      await onRefreshProjects();
      onSelectProject(res.project.id);
    } catch (err: unknown) {
      alert((err as Error).message);
    } finally {
      setCreating(false);
    }
  };

  const handleUploadFiles = async (fileList: FileList | File[] | null) => {
    if (!fileList || fileList.length === 0) return;
    const files = Array.from(fileList).filter((f) => /\.(epub|txt)$/i.test(f.name));
    if (files.length === 0) {
      alert('请选择 .epub 或 .txt 格式的电子书文件');
      return;
    }

    setUploading(true);
    try {
      let targetId = currentProject?.id;
      if (!targetId) {
        const defaultName = files[0].name.replace(/\.(epub|txt)$/i, '');
        const created = await api.createProject({ title: defaultName });
        targetId = created.project.id;
        await onRefreshProjects();
        onSelectProject(targetId);
      }
      await api.uploadFiles(targetId, files);
      await onRefreshCurrent(targetId);
      await onRefreshProjects();
    } catch (err: unknown) {
      alert((err as Error).message);
    } finally {
      setUploading(false);
    }
  };

  const handleMoveFile = async (index: number, delta: number) => {
    if (!currentProject) return;
    const target = index + delta;
    if (target < 0 || target >= sourceFiles.length) return;
    const next = [...sourceFiles];
    const [moved] = next.splice(index, 1);
    next.splice(target, 0, moved);
    await api.reorderFiles(
      currentProject.id,
      next.map((f) => f.id)
    );
    await onRefreshCurrent();
  };

  const handleDeleteFile = async (fileId: string, filename: string) => {
    if (!currentProject || !confirm(`确定删除文件《${filename}》及其解析章节吗？`)) return;
    await api.deleteFile(currentProject.id, fileId);
    await onRefreshCurrent();
    await onRefreshProjects();
  };

  const handleDeleteProject = async (pid: string, pTitle: string) => {
    if (!confirm(`确定彻底删除有声书项目《${pTitle}》吗？所有音频和剧本都会被清除。`)) return;
    await api.deleteProject(pid);
    await onRefreshProjects();
  };

  const handleOpenPreview = async (chapId: string) => {
    try {
      const res = await api.getChapter(chapId);
      setPreviewChapter(res.chapter);
    } catch (err: unknown) {
      alert((err as Error).message);
    }
  };

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
      {/* 左侧书架 */}
      <div className="space-y-4 lg:col-span-4">
        <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-xs">
          <h2 className="mb-3 flex items-center gap-2 text-base font-semibold text-stone-900">
            <FolderPlus className="h-4 w-4 text-amber-600" />
            新建有声书项目
          </h2>
          <form onSubmit={handleCreate} className="space-y-2.5">
            <input
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="书名 / 系列名（如：凡人修仙传）"
              className="w-full rounded-lg border border-stone-300 px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
            />
            <input
              type="text"
              value={author}
              onChange={(e) => setAuthor(e.target.value)}
              placeholder="作者（可选，导入 EPUB 会自动识别）"
              className="w-full rounded-lg border border-stone-300 px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
            />
            <button
              type="submit"
              disabled={creating || !title.trim()}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-stone-900 px-4 py-2 text-sm font-medium text-white hover:bg-stone-800 disabled:opacity-50"
            >
              {creating ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />}
              创建项目
            </button>
          </form>
        </div>

        <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-xs">
          <h3 className="mb-3 text-sm font-semibold text-stone-700">已有项目（{projects.length}）</h3>
          {projects.length === 0 ? (
            <div className="rounded-xl border border-dashed border-stone-200 py-8 text-center text-xs text-stone-400">
              还没有项目，创建或直接拖入电子书即可开始
            </div>
          ) : (
            <div className="space-y-2 select-none">
              {projects.map((p) => {
                const active = p.id === currentProject?.id;
                return (
                  <div
                    key={p.id}
                    role="button"
                    tabIndex={0}
                    onClick={() => onSelectProject(p.id)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        onSelectProject(p.id);
                      }
                    }}
                    className={`group flex cursor-pointer select-none items-center justify-between rounded-xl border p-3 transition ${
                      active
                        ? 'border-amber-500 bg-amber-50/70'
                        : 'border-stone-200 hover:border-stone-300 hover:bg-stone-50'
                    }`}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="truncate font-medium text-stone-900">{p.title}</div>
                      <div className="mt-0.5 text-xs text-stone-500">
                        {p.file_count} 个文件 · {p.chapter_count} 章 · {(p.total_chars / 10000).toFixed(1)} 万字
                      </div>
                    </div>
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        handleDeleteProject(p.id, p.title);
                      }}
                      className="rounded-lg p-1.5 text-stone-400 opacity-0 transition hover:bg-rose-50 hover:text-rose-600 group-hover:opacity-100"
                      title="删除项目"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* 右侧导入区与章节结构 */}
      <div className="space-y-4 lg:col-span-8">
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragOver(false);
            handleUploadFiles(e.dataTransfer.files);
          }}
          className={`flex flex-col items-center justify-center rounded-2xl border-2 border-dashed p-8 text-center transition ${
            dragOver ? 'border-amber-500 bg-amber-50/60' : 'border-stone-300 bg-white'
          }`}
        >
          <div className="mb-3 rounded-full bg-amber-100 p-3 text-amber-700">
            {uploading ? <Loader2 className="h-6 w-6 animate-spin" /> : <Upload className="h-6 w-6" />}
          </div>
          <h3 className="text-base font-semibold text-stone-900">
            {currentProject ? `为《${currentProject.title}》批量导入电子书` : '拖入多本 EPUB / TXT 自动建书'}
          </h3>
          <p className="mt-1 text-xs text-stone-500">
            支持一次性选择多卷 / 多本 <code className="rounded bg-stone-100 px-1">.epub</code> 或{' '}
            <code className="rounded bg-stone-100 px-1">.txt</code>（自动识别 UTF-8 / GB18030 / Big5 编码与中文章回标题）
          </p>
          <label className="mt-4 inline-flex cursor-pointer items-center gap-2 rounded-xl bg-amber-600 px-5 py-2.5 text-sm font-medium text-white hover:bg-amber-700">
            <BookOpen className="h-4 w-4" />
            选择多本电子书文件
            <input
              type="file"
              multiple
              accept=".epub,.txt"
              className="hidden"
              onChange={(e) => {
                handleUploadFiles(e.target.files);
                e.target.value = '';
              }}
            />
          </label>
        </div>

        {currentProject && (
          <>
            {/* 源文件列表 */}
            <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-xs">
              <div className="mb-3 flex items-center justify-between">
                <h3 className="text-sm font-semibold text-stone-800">
                  已导入源文件（{sourceFiles.length} 个，可调整卷顺序）
                </h3>
                {chapters.length > 0 && (
                  <button
                    onClick={onGoNextStep}
                    className="rounded-lg bg-amber-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-amber-700"
                  >
                    下一步：AI 浏览剧情与选角 →
                  </button>
                )}
              </div>
              {sourceFiles.length === 0 ? (
                <div className="py-6 text-center text-xs text-stone-400">尚未导入文件，请先上传 EPUB 或 TXT</div>
              ) : (
                <div className="space-y-2">
                  {sourceFiles.map((sf, idx) => (
                    <div
                      key={sf.id}
                      className="flex items-center justify-between rounded-xl border border-stone-200 bg-stone-50/60 px-3.5 py-2.5 text-sm"
                    >
                      <div className="flex min-w-0 items-center gap-3">
                        <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-stone-200 text-xs font-semibold text-stone-700">
                          {idx + 1}
                        </span>
                        <FileText className="h-4 w-4 shrink-0 text-amber-600" />
                        <div className="min-w-0">
                          <div className="truncate font-medium text-stone-800">{sf.filename}</div>
                          <div className="text-xs text-stone-500">
                            {sf.file_type.toUpperCase()} · {sf.chapter_count} 章 · {(sf.char_count / 10000).toFixed(2)} 万字
                          </div>
                        </div>
                      </div>
                      <div className="flex items-center gap-1">
                        <button
                          onClick={() => handleMoveFile(idx, -1)}
                          disabled={idx === 0}
                          className="rounded p-1.5 text-stone-500 hover:bg-stone-200 disabled:opacity-30"
                          title="上移"
                        >
                          <ArrowUp className="h-3.5 w-3.5" />
                        </button>
                        <button
                          onClick={() => handleMoveFile(idx, 1)}
                          disabled={idx === sourceFiles.length - 1}
                          className="rounded p-1.5 text-stone-500 hover:bg-stone-200 disabled:opacity-30"
                          title="下移"
                        >
                          <ArrowDown className="h-3.5 w-3.5" />
                        </button>
                        <button
                          onClick={() => handleDeleteFile(sf.id, sf.filename)}
                          className="rounded p-1.5 text-stone-400 hover:bg-rose-50 hover:text-rose-600"
                          title="移除"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* 章节列表 */}
            <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-xs">
              <h3 className="mb-3 text-sm font-semibold text-stone-800">
                解析章节目录（共 {chapters.length} 章）
              </h3>
              <div className="max-h-80 divide-y divide-stone-100 overflow-y-auto">
                {chapters.map((ch) => (
                  <div key={ch.id} className="flex items-center justify-between py-2 text-sm">
                    <div className="min-w-0 flex-1 pr-4">
                      <span className="mr-2 font-mono text-xs text-stone-400">#{ch.chapter_index}</span>
                      <span className="font-medium text-stone-800">{ch.title}</span>
                      {ch.volume_title && (
                        <span className="ml-2 rounded bg-stone-100 px-1.5 py-0.5 text-[11px] text-stone-500">
                          {ch.volume_title}
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-3 text-xs text-stone-500">
                      <span>{ch.char_count} 字</span>
                      <button
                        onClick={() => handleOpenPreview(ch.id)}
                        className="inline-flex items-center gap-1 rounded-md border border-stone-200 px-2 py-1 text-stone-600 hover:bg-stone-100"
                      >
                        <Eye className="h-3 w-3" />
                        原文
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </>
        )}
      </div>

      {/* 原文预览弹窗 */}
      {previewChapter && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/50 p-4">
          <div className="flex max-h-[85vh] w-full max-w-2xl flex-col rounded-2xl bg-white shadow-2xl">
            <div className="flex items-center justify-between border-b border-stone-200 px-5 py-3.5">
              <h3 className="font-semibold text-stone-900">{previewChapter.title}</h3>
              <button
                onClick={() => setPreviewChapter(null)}
                className="rounded-lg px-2 py-1 text-xs text-stone-500 hover:bg-stone-100"
              >
                关闭
              </button>
            </div>
            <div className="flex-1 overflow-y-auto whitespace-pre-wrap p-5 text-sm leading-relaxed text-stone-700">
              {previewChapter.raw_text}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
