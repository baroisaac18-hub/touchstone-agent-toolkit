package com.marvis.cifixture;

import android.app.Activity;
import android.os.Bundle;
import android.widget.TextView;

public class MainActivity extends Activity {
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        TextView tv = new TextView(this);
        tv.setId(android.R.id.text1);
        tv.setText("Hello CI");
        setContentView(tv);
    }
}
