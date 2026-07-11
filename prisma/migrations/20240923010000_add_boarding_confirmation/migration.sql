-- AlterTable
ALTER TABLE `Boarding`
    ADD COLUMN `boarded` BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN `boarded_at` DATETIME(3) NULL;
