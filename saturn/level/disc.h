/* The disc's root directory, read once and shared (each list takes a large piece of the heap: one
 * per loader left too little, and the sound's failed to load). In audio.c. */
#ifndef DISC_H
#define DISC_H

#include <yaul.h>

const cdfs_filelist_t *disc_files(void);                       /* NULL if it couldn't be read */
const cdfs_filelist_entry_t *disc_find(const char *name, uint32_t len, uint32_t min_size);
bool disc_read(uint32_t fad, void *dst, uint32_t bytes);      /* sectors from fad (whole sectors written) */
bool disc_transfer(void *dst, uint32_t nsec);                  /* sectors waiting in the CD block's partition 0 */

#endif
