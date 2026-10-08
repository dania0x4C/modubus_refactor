-- AlterTable
ALTER TABLE `TrafficControl` ADD COLUMN `time_text` TEXT NULL,
    ADD COLUMN `schedule` JSON NULL,
    ADD COLUMN `operation` JSON NULL,
    ADD COLUMN `operation_at` DATETIME(3) NULL;
