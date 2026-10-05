-- AlterTable
ALTER TABLE `HelpRequest` ADD COLUMN `needs` VARCHAR(191) NOT NULL DEFAULT '',
    ADD COLUMN `note` VARCHAR(60) NULL;

-- AlterTable
ALTER TABLE `UserFavorite` ADD COLUMN `station_name` VARCHAR(191) NULL;

-- AlterTable
ALTER TABLE `UserRequire` MODIFY `require` ENUM('SLOWER', 'WHEELCHAIR', 'BUS_NUMBER', 'BOARDING_GUIDE', 'SEAT') NOT NULL DEFAULT 'SLOWER';

-- CreateTable
CREATE TABLE `HelpMessage` (
    `id` INTEGER NOT NULL AUTO_INCREMENT,
    `help_request_id` INTEGER NOT NULL,
    `sender_id` INTEGER NOT NULL,
    `code` VARCHAR(30) NOT NULL,
    `created_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),

    INDEX `HelpMessage_help_request_id_idx`(`help_request_id`),
    PRIMARY KEY (`id`)
) DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

-- AddForeignKey
ALTER TABLE `HelpMessage` ADD CONSTRAINT `HelpMessage_help_request_id_fkey` FOREIGN KEY (`help_request_id`) REFERENCES `HelpRequest`(`id`) ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE `HelpMessage` ADD CONSTRAINT `HelpMessage_sender_id_fkey` FOREIGN KEY (`sender_id`) REFERENCES `User`(`id`) ON DELETE RESTRICT ON UPDATE CASCADE;

