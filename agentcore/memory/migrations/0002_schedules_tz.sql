-- 0002：提醒/计划任务持久化任务级时区（M14：首次按请求 tz，后续 tick/详情/列表统一）。
ALTER TABLE schedules ADD COLUMN IF NOT EXISTS tz TEXT NOT NULL DEFAULT '';
