-- AlterTable
ALTER TABLE `HelpRequest` ADD COLUMN `vehicleno` VARCHAR(191) NULL,
    MODIFY `latitude` DOUBLE NULL,
    MODIFY `longitude` DOUBLE NULL;
