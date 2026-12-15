// SPDX-License-Identifier: AGPL-3.0-only
package io.penlink.app;

import android.content.Context;
import android.util.AttributeSet;
import android.view.SurfaceView;

/** SurfaceView que mantiene la relacion de aspecto del video (letterbox). */
public class AspectSurfaceView extends SurfaceView {
    private int videoWidth = 1920;
    private int videoHeight = 1080;

    public AspectSurfaceView(Context context) {
        super(context);
        setFocusable(false);
        setFocusableInTouchMode(false);
        setClickable(false);
    }

    public AspectSurfaceView(Context context, AttributeSet attrs) {
        super(context, attrs);
        setFocusable(false);
        setFocusableInTouchMode(false);
        setClickable(false);
    }

    public void setVideoSize(int width, int height) {
        if (width > 0 && height > 0 && (width != videoWidth || height != videoHeight)) {
            videoWidth = width;
            videoHeight = height;
            requestLayout();
            invalidate();
        }
    }

    @Override
    protected void onMeasure(int widthSpec, int heightSpec) {
        int maxWidth = MeasureSpec.getSize(widthSpec);
        int maxHeight = MeasureSpec.getSize(heightSpec);
        if (maxWidth <= 0 || maxHeight <= 0) {
            super.onMeasure(widthSpec, heightSpec);
            return;
        }
        float aspect = (float) videoWidth / (float) videoHeight;
        int width = maxWidth;
        int height = Math.round(maxWidth / aspect);
        if (height > maxHeight) {
            height = maxHeight;
            width = Math.round(maxHeight * aspect);
        }
        setMeasuredDimension(width, height);
    }
}
