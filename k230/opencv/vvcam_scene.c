/* Set the K230 vvcam scene before OpenCV creates the capture pipeline.
 *
 * The Debian image may be built with GC2093 defaults while the attached
 * LCKFB camera is OV5647.  In that state VideoCapture cannot complete its
 * first VIDIOC_G_FMT.  This helper sends the six private scene controls used
 * by the official k230_linux_sdk v4l2-drm-scene example.
 */

#include <errno.h>
#include <fcntl.h>
#include <linux/videodev2.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

#define SCENE_CID_BASE 0x00980900

static int set_scene(const char *device, const char *sensor,
                     const char *scene_path, const char *xml_file,
                     const char *manual_json, const char *auto_json,
                     int mode) {
    int fd = open(device, O_RDWR | O_NONBLOCK);
    if (fd < 0) {
        fprintf(stderr, "open %s failed: %s\n", device, strerror(errno));
        return 1;
    }

    struct v4l2_ext_control control[6];
    struct v4l2_ext_controls controls;
    memset(control, 0, sizeof(control));
    memset(&controls, 0, sizeof(controls));

    char *strings[5] = {
        (char *)scene_path, (char *)sensor, (char *)xml_file,
        (char *)manual_json, (char *)auto_json,
    };
    for (unsigned int index = 0; index < 5; ++index) {
        control[index].id = SCENE_CID_BASE + index;
        control[index].size = (unsigned int)strlen(strings[index]) + 1;
        control[index].string = strings[index];
    }
    control[5].id = SCENE_CID_BASE + 5;
    control[5].value = mode;

    controls.ctrl_class = V4L2_CTRL_CLASS_USER;
    controls.count = 6;
    controls.controls = control;

    if (ioctl(fd, VIDIOC_S_EXT_CTRLS, &controls) < 0) {
        fprintf(stderr, "VIDIOC_S_EXT_CTRLS failed at index %u: %s\n",
                controls.error_idx, strerror(errno));
        close(fd);
        return 2;
    }
    close(fd);
    printf("scene set: device=%s sensor=%s mode=%d\n", device, sensor, mode);
    return 0;
}

int main(int argc, char **argv) {
    const char *device = argc > 1 ? argv[1] : "/dev/video1";
    const char *sensor = argc > 2 ? argv[2] : "ov5647";
    const char *scene_path = "/etc/vvcam";
    const char *xml_file = "ov5647.xml";
    const char *manual_json = "ov5647.manual.json";
    const char *auto_json = "ov5647.auto.json";

    if (strcmp(sensor, "gc2093") == 0) {
        xml_file = "gc2093-1920x1080.xml";
        manual_json = "gc2093-1920x1080_manual.json";
        auto_json = "gc2093-1920x1080_auto.json";
    }
    return set_scene(device, sensor, scene_path, xml_file,
                     manual_json, auto_json, 0);
}
