-- AlterTable
ALTER TABLE `HelpRequest` ADD COLUMN `accepted_at` DATETIME(3) NULL,
    ADD COLUMN `finished_at` DATETIME(3) NULL,
    MODIFY `status` ENUM('PENDING', 'ACCEPTED', 'COMPLETED', 'CANCELLED') NOT NULL DEFAULT 'PENDING';

-- CreateIndex
CREATE INDEX `HelpRequest_helper_id_status_idx` ON `HelpRequest`(`helper_id`, `status`);
