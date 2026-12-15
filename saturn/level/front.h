/* The front end: the loading screen (the logo) and the title (the knocker), in VDP2's 704x448
 * interlaced mode, before the level's own display. See front.c. */
#ifndef FRONT_H
#define FRONT_H

#include <stdbool.h>

void front_logo_begin(void);   /* the logo up (while the level loads behind it) */
void front_logo_end(void);     /* ... and down */
void front_title(void);        /* the knocker until START, Marley in it, to black */
void front_end(void);          /* the game's display mode back (still black) */
bool front_fade_in(void);      /* each of the game's first frames: true while it's to stay black and still (the door) */

#endif
