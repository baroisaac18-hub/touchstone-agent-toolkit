package com.marvis.cifixture;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertTrue;

import android.content.Context;
import android.graphics.Bitmap;
import android.os.Build;
import android.widget.TextView;

import androidx.test.core.app.ActivityScenario;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;

import org.junit.Test;
import org.junit.runner.RunWith;

import java.io.File;
import java.io.FileOutputStream;

@RunWith(AndroidJUnit4.class)
public class SmokeTest {

    @Test
    public void launchActivityAndCaptureScreenshot() throws Exception {
        try (ActivityScenario<MainActivity> scenario = ActivityScenario.launch(MainActivity.class)) {
            scenario.onActivity(activity -> {
                TextView tv = activity.findViewById(android.R.id.text1);
                assertEquals("Hello CI", tv.getText().toString());
            });
            InstrumentationRegistry.getInstrumentation().waitForIdleSync();

            Bitmap bitmap = InstrumentationRegistry.getInstrumentation().getUiAutomation().takeScreenshot();
            assertTrue("screenshot bitmap is empty", bitmap != null && bitmap.getWidth() > 0);

            Context target = InstrumentationRegistry.getInstrumentation().getTargetContext();
            File dir = new File(target.getExternalFilesDir(null), "additional_test_output/screenshots");
            assertTrue("cannot create screenshot dir", dir.exists() || dir.mkdirs());
            File out = new File(dir, "main-api" + Build.VERSION.SDK_INT + ".png");
            try (FileOutputStream fos = new FileOutputStream(out)) {
                bitmap.compress(Bitmap.CompressFormat.PNG, 100, fos);
            }
            assertTrue("screenshot file too small: " + out.length(), out.length() > 1000);
        }
    }
}
