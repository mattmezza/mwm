#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <X11/Xatom.h>
#include <X11/extensions/Xrandr.h>

/* Give a dummy Xorg output a stable EDID to exercise connector changes. */
int
main(int argc, char **argv)
{
	if (argc != 3)
		return 1;
	Display *dpy = XOpenDisplay(NULL);
	if (!dpy)
		return 1;
	XRRScreenResources *resources = XRRGetScreenResources(dpy, DefaultRootWindow(dpy));
	RROutput output = None;
	for (int i = 0; resources && i < resources->noutput; i++) {
		XRROutputInfo *info = XRRGetOutputInfo(dpy, resources, resources->outputs[i]);
		if (info) {
			if (!strcmp(info->name, argv[1]))
				output = resources->outputs[i];
			XRRFreeOutputInfo(info);
		}
	}
	if (!output) {
		fprintf(stderr, "Unknown output %s\n", argv[1]);
		return 1;
	}
	Atom edid = XInternAtom(dpy, "EDID", False);
	if (!strcmp(argv[2], "-"))
		XRRDeleteOutputProperty(dpy, output, edid);
	else {
		unsigned char block[128] = {0, 255, 255, 255, 255, 255, 255, 0,
		                            [8] = 0x36, [9] = 0xed, [18] = 1, [19] = 4};
		block[12] = (unsigned char)atoi(argv[2]);
		for (int i = 0; i < 127; i++)
			block[127] -= block[i];
		XRRChangeOutputProperty(dpy, output, edid, XA_INTEGER, 8, PropModeReplace,
		                        block, sizeof block);
	}
	XRRFreeScreenResources(resources);
	XCloseDisplay(dpy);
	return 0;
}
