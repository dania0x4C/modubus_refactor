-- CreateTable
CREATE TABLE `TrafficControl` (
    `id` INTEGER NOT NULL AUTO_INCREMENT,
    `acc_id` VARCHAR(20) NOT NULL,
    `segment_no` INTEGER NOT NULL,
    `road` VARCHAR(191) NOT NULL,
    `start_name` VARCHAR(191) NULL,
    `end_name` VARCHAR(191) NULL,
    `point_name` VARCHAR(191) NULL,
    `direction` VARCHAR(10) NOT NULL,
    `closure` VARCHAR(10) NOT NULL,
    `grade` ENUM('CONFIRMED', 'ESTIMATED', 'UNSPECIFIED') NOT NULL,
    `notice` ENUM('DETOUR', 'WARNING') NOT NULL,
    `reason` TEXT NULL,
    `original_text` TEXT NOT NULL,
    `starts_at` DATETIME(3) NOT NULL,
    `ends_at` DATETIME(3) NOT NULL,
    `first_seen_at` DATETIME(3) NOT NULL,
    `last_seen_at` DATETIME(3) NOT NULL,
    `cleared_at` DATETIME(3) NULL,

    INDEX `TrafficControl_ends_at_idx`(`ends_at`),
    UNIQUE INDEX `TrafficControl_acc_id_segment_no_key`(`acc_id`, `segment_no`),
    PRIMARY KEY (`id`)
) DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

-- CreateTable
CREATE TABLE `TrafficControlStop` (
    `id` INTEGER NOT NULL AUTO_INCREMENT,
    `control_id` INTEGER NOT NULL,
    `ars_id` VARCHAR(10) NOT NULL,
    `station_name` VARCHAR(191) NOT NULL,
    `boundary` BOOLEAN NOT NULL DEFAULT false,
    `routes` TEXT NOT NULL,

    INDEX `TrafficControlStop_ars_id_idx`(`ars_id`),
    INDEX `TrafficControlStop_control_id_idx`(`control_id`),
    PRIMARY KEY (`id`)
) DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

-- AddForeignKey
ALTER TABLE `TrafficControlStop` ADD CONSTRAINT `TrafficControlStop_control_id_fkey` FOREIGN KEY (`control_id`) REFERENCES `TrafficControl`(`id`) ON DELETE CASCADE ON UPDATE CASCADE;

