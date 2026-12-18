import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";

import { PageShell } from "../components/layout/PageShell";
import { Badge } from "../components/ui/badge";
import { BoundedTagRows } from "../components/ui/BoundedTagRows";
import { Button } from "../components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "../components/ui/card";
import { Input } from "../components/ui/input";
import { Label } from "../components/ui/label";
import { Pagination, usePaginationScroll } from "../components/ui/pagination";
import { cn } from "../components/ui/utils";
import { ApiError, storiesApi } from "../lib/api";
import type { StoryBankEntry, User } from "../lib/types";

interface PageProps {
  user: User;
}

function parseTagsInput(raw: string): string[] {
  return Array.from(
    new Set(
      raw
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean),
    ),
  );
}

function StoryCard({
  story,
  onSave,
  onDelete,
  isSaving,
  isDeleting,
}: {
  story: StoryBankEntry;
  onSave: (
    id: string,
    payload: {
      title: string;
      situation: string;
      task: string;
      action: string;
      result: string;
      tags: string[];
    },
  ) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
  isSaving: boolean;
  isDeleting: boolean;
}) {
  const [editing, setEditing] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [title, setTitle] = useState(story.title);
  const [situation, setSituation] = useState(story.situation);
  const [task, setTask] = useState(story.task);
  const [action, setAction] = useState(story.action);
  const [result, setResult] = useState(story.result);
  const [tagsText, setTagsText] = useState(story.tags.join(", "));
  const [editError, setEditError] = useState<string | null>(null);

  const openEditor = () => {
    setTitle(story.title);
    setSituation(story.situation);
    setTask(story.task);
    setAction(story.action);
    setResult(story.result);
    setTagsText(story.tags.join(", "));
    setEditError(null);
    setEditing(true);
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (
      !title.trim() ||
      !situation.trim() ||
      !task.trim() ||
      !action.trim() ||
      !result.trim()
    ) {
      setEditError("All STAR fields and title are required.");
      return;
    }
    try {
      await onSave(story.id, {
        title: title.trim(),
        situation: situation.trim(),
        task: task.trim(),
        action: action.trim(),
        result: result.trim(),
        tags: parseTagsInput(tagsText),
      });
      setEditing(false);
      setEditError(null);
    } catch (err) {
      setEditError(err instanceof ApiError ? err.message : "Failed to update story.");
    }
  };

  return (
    <Card data-testid={`story-card-${story.id}`}>
      <CardHeader className="border-b border-[var(--border-hairline)] pb-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 flex-1 space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <CardTitle className="text-2xl">{story.title}</CardTitle>
              {story.source_turn_id ? (
                <Badge variant="accent">Captured from Interview</Badge>
              ) : null}
            </div>
            {story.tags.length > 0 ? (
              <BoundedTagRows
                items={story.tags}
                getKey={(tag) => tag}
                gapPx={6}
                maxRows={3}
                testId={`story-card-tags-${story.id}`}
                renderItem={(tag) => <Badge className="whitespace-nowrap">{tag}</Badge>}
              />
            ) : null}
          </div>

          <div className="flex shrink-0 items-center gap-2">
            {!editing ? (
              <Button variant="outline" size="sm" onClick={openEditor}>
                Edit
              </Button>
            ) : null}
            {confirmDelete ? (
              <>
                <Button
                  variant="primary"
                  size="sm"
                  disabled={isDeleting}
                  onClick={() => void onDelete(story.id)}
                >
                  {isDeleting ? "Deleting..." : "Confirm"}
                </Button>
                <Button variant="ghost" size="sm" onClick={() => setConfirmDelete(false)}>
                  Cancel
                </Button>
              </>
            ) : (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => setConfirmDelete(true)}
                className="text-[var(--signal-red)] hover:bg-[var(--signal-red-bg)] hover:text-[var(--signal-red)]"
              >
                Delete
              </Button>
            )}
          </div>
        </div>
      </CardHeader>

      <CardContent className="pt-5">
        {editing ? (
          <form onSubmit={handleSave} className="space-y-3">
            {editError ? (
              <p className="rounded border border-[#F0C6C5] bg-[var(--signal-red-bg)] px-3 py-2 text-xs text-[var(--signal-red)]">
                {editError}
              </p>
            ) : null}

            <div className="space-y-1">
              <Label>Title</Label>
              <Input value={title} onChange={(e) => setTitle(e.target.value)} />
            </div>

            <div className="grid gap-3 md:grid-cols-2">
              <div className="space-y-1">
                <Label>Situation</Label>
                <textarea
                  rows={3}
                  value={situation}
                  onChange={(e) => setSituation(e.target.value)}
                  className="w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--ink-primary)] focus-visible:outline-none focus-visible:border-[var(--ink-primary)]"
                />
              </div>
              <div className="space-y-1">
                <Label>Task</Label>
                <textarea
                  rows={3}
                  value={task}
                  onChange={(e) => setTask(e.target.value)}
                  className="w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--ink-primary)] focus-visible:outline-none focus-visible:border-[var(--ink-primary)]"
                />
              </div>
              <div className="space-y-1">
                <Label>Action</Label>
                <textarea
                  rows={3}
                  value={action}
                  onChange={(e) => setAction(e.target.value)}
                  className="w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--ink-primary)] focus-visible:outline-none focus-visible:border-[var(--ink-primary)]"
                />
              </div>
              <div className="space-y-1">
                <Label>Result</Label>
                <textarea
                  rows={3}
                  value={result}
                  onChange={(e) => setResult(e.target.value)}
                  className="w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--ink-primary)] focus-visible:outline-none focus-visible:border-[var(--ink-primary)]"
                />
              </div>
            </div>

            <div className="space-y-1">
              <Label>Tags (comma-separated: themes &amp; question archetypes)</Label>
              <Input
                value={tagsText}
                onChange={(e) => setTagsText(e.target.value)}
                placeholder="ownership, conflict, tell-me-about-a-time"
              />
            </div>

            <div className="flex items-center justify-end gap-2 pt-2">
              <Button type="button" variant="ghost" size="sm" onClick={() => setEditing(false)}>
                Cancel
              </Button>
              <Button type="submit" size="sm" disabled={isSaving}>
                {isSaving ? "Saving..." : "Save Changes"}
              </Button>
            </div>
          </form>
        ) : (
          <div className="grid gap-4 md:grid-cols-2">
            <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3.5">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-secondary)]">
                Situation
              </div>
              <p className="mt-1 text-xs leading-relaxed text-[var(--ink-primary)]">
                {story.situation}
              </p>
            </div>
            <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3.5">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-secondary)]">
                Task
              </div>
              <p className="mt-1 text-xs leading-relaxed text-[var(--ink-primary)]">{story.task}</p>
            </div>
            <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3.5">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-secondary)]">
                Action
              </div>
              <p className="mt-1 text-xs leading-relaxed text-[var(--ink-primary)]">
                {story.action}
              </p>
            </div>
            <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3.5">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--signal-green)]">
                Result
              </div>
              <p className="mt-1 text-xs leading-relaxed text-[var(--ink-primary)]">
                {story.result}
              </p>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

const STORY_PAGE_SIZE = 5;

export function StoryBankPage({ user }: PageProps) {
  const queryClient = useQueryClient();
  const [selectedTag, setSelectedTag] = useState<string>("");
  const [page, setPage] = useState(1);
  const [drawerOpen, setDrawerOpen] = useState(false);

  const [newTitle, setNewTitle] = useState("");
  const [newSituation, setNewSituation] = useState("");
  const [newTask, setNewTask] = useState("");
  const [newAction, setNewAction] = useState("");
  const [newResult, setNewResult] = useState("");
  const [newTags, setNewTags] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  const { data: allStories = [] } = useQuery({
    queryKey: ["stories", "all"],
    queryFn: () => storiesApi.list(),
  });

  const { data: stories = [], isLoading } = useQuery({
    queryKey: ["stories", selectedTag],
    queryFn: () => storiesApi.list(selectedTag ? { tag: selectedTag } : undefined),
  });

  const availableTags = useMemo(() => {
    const map = new Map<string, string>();
    for (const st of allStories) {
      for (const tag of st.tags) {
        const key = tag.toLowerCase();
        if (!map.has(key)) map.set(key, tag);
      }
    }
    return Array.from(map.values()).sort((a, b) => a.localeCompare(b));
  }, [allStories]);

  const createMutation = useMutation({
    mutationFn: () =>
      storiesApi.create({
        title: newTitle.trim(),
        situation: newSituation.trim(),
        task: newTask.trim(),
        action: newAction.trim(),
        result: newResult.trim(),
        tags: parseTagsInput(newTags),
      }),
    onSuccess: () => {
      setNewTitle("");
      setNewSituation("");
      setNewTask("");
      setNewAction("");
      setNewResult("");
      setNewTags("");
      setFormError(null);
      setDrawerOpen(false);
      cancelPendingScroll();
      setPage(1);
      void queryClient.invalidateQueries({ queryKey: ["stories"] });
    },
    onError: (err) => {
      setFormError(err instanceof ApiError ? err.message : "Failed to save story.");
    },
  });

  const updateMutation = useMutation({
    mutationFn: ({
      id,
      payload,
    }: {
      id: string;
      payload: {
        title: string;
        situation: string;
        task: string;
        action: string;
        result: string;
        tags: string[];
      };
    }) => storiesApi.update(id, payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["stories"] });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => storiesApi.remove(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["stories"] });
    },
  });

  const totalPages = Math.max(1, Math.ceil(stories.length / STORY_PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const { requestScrollForPage, cancelPendingScroll } = usePaginationScroll(safePage);
  const pagedStories = useMemo(
    () => stories.slice((safePage - 1) * STORY_PAGE_SIZE, safePage * STORY_PAGE_SIZE),
    [stories, safePage],
  );

  useEffect(() => {
    if (page > totalPages) {
      setPage(totalPages);
    }
  }, [page, totalPages]);

  const handleCreateSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (
      !newTitle.trim() ||
      !newSituation.trim() ||
      !newTask.trim() ||
      !newAction.trim() ||
      !newResult.trim()
    ) {
      setFormError("Please fill in Title, Situation, Task, Action, and Result.");
      return;
    }
    createMutation.mutate();
  };

  return (
    <PageShell user={user}>
      <div className="mx-auto max-w-[980px] space-y-6">
        <div className="flex flex-wrap items-end justify-between gap-4 border-b border-[var(--border-hairline)] pb-5">
          <div>
            <p className="text-[11px] font-medium uppercase tracking-[0.14em] text-[var(--ink-secondary)]">
              STAR Behavioral Index
            </p>
            <h1 className="font-editorial text-4xl text-[var(--ink-primary)]">
              Personal Story Bank
            </h1>
            <p className="mt-1 text-sm text-[var(--ink-secondary)]">
              Curate reusable STAR anecdotes tagged by behavioral theme and question archetype.
            </p>
          </div>
          <Button onClick={() => setDrawerOpen((prev) => !prev)}>
            {drawerOpen ? "Close New Story" : "+ New Story"}
          </Button>
        </div>

        {/* New Story Drawer */}
        {drawerOpen ? (
          <Card data-testid="new-story-drawer" className="border-[var(--ink-primary)]">
            <CardHeader>
              <CardTitle>New STAR Story</CardTitle>
              <CardDescription>
                Structure a high-signal anecdote with concrete metrics and reusable tags.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <form onSubmit={handleCreateSubmit} className="space-y-4">
                {formError ? (
                  <div className="rounded-md border border-[#F0C6C5] bg-[var(--signal-red-bg)] px-3.5 py-2.5 text-xs text-[var(--signal-red)]">
                    {formError}
                  </div>
                ) : null}

                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="space-y-1.5">
                    <Label htmlFor="story-title">Story Title</Label>
                    <Input
                      id="story-title"
                      value={newTitle}
                      onChange={(e) => setNewTitle(e.target.value)}
                      placeholder="e.g., Checkout Latency Migration Under Load"
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="story-tags">Tags (themes &amp; archetypes, comma-separated)</Label>
                    <Input
                      id="story-tags"
                      value={newTags}
                      onChange={(e) => setNewTags(e.target.value)}
                      placeholder="ownership, conflict, tell-me-about-a-time"
                    />
                  </div>
                </div>

                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="space-y-1.5">
                    <Label htmlFor="story-situation">Situation</Label>
                    <textarea
                      id="story-situation"
                      rows={3}
                      value={newSituation}
                      onChange={(e) => setNewSituation(e.target.value)}
                      placeholder="Context, scale, and constraints..."
                      className="w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2 text-sm text-[var(--ink-primary)] focus-visible:outline-none focus-visible:border-[var(--ink-primary)]"
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="story-task">Task</Label>
                    <textarea
                      id="story-task"
                      rows={3}
                      value={newTask}
                      onChange={(e) => setNewTask(e.target.value)}
                      placeholder="Your explicit goal or responsibility..."
                      className="w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2 text-sm text-[var(--ink-primary)] focus-visible:outline-none focus-visible:border-[var(--ink-primary)]"
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="story-action">Action</Label>
                    <textarea
                      id="story-action"
                      rows={3}
                      value={newAction}
                      onChange={(e) => setNewAction(e.target.value)}
                      placeholder="Specific decisions, trade-offs, and steps you led..."
                      className="w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2 text-sm text-[var(--ink-primary)] focus-visible:outline-none focus-visible:border-[var(--ink-primary)]"
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="story-result">Result</Label>
                    <textarea
                      id="story-result"
                      rows={3}
                      value={newResult}
                      onChange={(e) => setNewResult(e.target.value)}
                      placeholder="Measurable impact and lessons learned..."
                      className="w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2 text-sm text-[var(--ink-primary)] focus-visible:outline-none focus-visible:border-[var(--ink-primary)]"
                    />
                  </div>
                </div>

                <div className="flex items-center justify-end gap-3">
                  <Button type="button" variant="outline" onClick={() => setDrawerOpen(false)}>
                    Cancel
                  </Button>
                  <Button type="submit" disabled={createMutation.isPending}>
                    {createMutation.isPending ? "Saving..." : "Save Story"}
                  </Button>
                </div>
              </form>
            </CardContent>
          </Card>
        ) : null}

        {/* Tag Filter Pills */}
        <BoundedTagRows
          items={[
            { id: "__all__", label: `All (${allStories.length})`, isAll: true },
            ...availableTags.map((tag) => ({ id: tag, label: tag, isAll: false })),
          ]}
          getKey={(item) => item.id}
          gapPx={8}
          maxRows={3}
          testId="story-bank-tag-filters"
          renderItem={(item) => {
            const active = item.isAll
              ? selectedTag === ""
              : selectedTag.toLowerCase() === item.label.toLowerCase();
            return (
              <button
                type="button"
                onClick={() => {
                  cancelPendingScroll();
                  setSelectedTag(item.isAll ? "" : active ? "" : item.label);
                  setPage(1);
                }}
                className={cn(
                  "whitespace-nowrap rounded-full border px-3 py-1 text-xs font-medium transition-colors cursor-pointer",
                  item.isAll
                    ? active
                      ? "border-[var(--ink-primary)] bg-[var(--ink-primary)] text-white"
                      : "border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
                    : active
                      ? "border-[var(--accent-primary)] bg-[var(--accent-primary)] text-white"
                      : "border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]",
                )}
              >
                {item.label}
              </button>
            );
          }}
        />

        {/* Stories List */}
        {isLoading ? (
          <div className="py-12 text-center text-sm text-[var(--ink-secondary)]">
            Loading story bank...
          </div>
        ) : stories.length === 0 ? (
          <Card>
            <CardContent className="space-y-3 p-10 text-center">
              <p className="text-sm text-[var(--ink-secondary)]">
                {selectedTag
                  ? `No stories tagged "${selectedTag}".`
                  : "No STAR stories saved yet. Capture one from any session report or add one manually."}
              </p>
              <Button size="sm" onClick={() => setDrawerOpen(true)}>
                + New Story
              </Button>
            </CardContent>
          </Card>
        ) : (
          <div className="space-y-4">
            {pagedStories.map((story) => (
              <StoryCard
                key={story.id}
                story={story}
                isSaving={updateMutation.isPending}
                isDeleting={deleteMutation.isPending}
                onSave={async (id, payload) => {
                  await updateMutation.mutateAsync({ id, payload });
                }}
                onDelete={async (id) => {
                  await deleteMutation.mutateAsync(id);
                }}
              />
            ))}
            <Pagination
              page={safePage}
              totalPages={totalPages}
              onPageChange={(nextPage) => {
                requestScrollForPage(nextPage);
                setPage(nextPage);
              }}
              labelPrefix={`${stories.length} stories`}
            />
          </div>
        )}
      </div>
    </PageShell>
  );
}
