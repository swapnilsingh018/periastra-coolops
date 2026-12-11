// Periastra CoolOps v0.4.0 — High-Detail GB200 NVL72 Skived-Fin Cold Plate (units: mm)
L_cp = 140.0; W_cp = 110.0; flange = 9.0;
t_base = 2.2; h_fin = 3.2; t_lid = 1.6;
N_ch = 84; w_ch = 0.35; w_fin = 0.35; L_ch = 104.0;
t_sub = 1.8; t_die = 0.775; t_tim = 0.14;

module chamfer_plate(lx, ly, lz, c=5) {
    linear_extrude(height=lz)
        polygon([[c,0],[lx-c,0],[lx,c],[lx,ly-c],[lx-c,ly],[c,ly],[0,ly-c],[0,c]]);
}

module package_stack() {
    color([0.12,0.38,0.25]) translate([4,4,0]) chamfer_plate(L_cp-8, W_cp-8, t_sub, 4.5);
    for (s=[-1,1]) {
        yc = W_cp/2 + s*23.0;
        color([0.18,0.23,0.30]) translate([(L_cp-44.0)/2, yc-36.0/2, t_sub+0.45])
            cube([44.0,36.0,t_die]);
        for (sx=[-1,1], sy=[-1,1]) {
            hx = sx<0 ? (L_cp-44.0)/2-11.0-2 : (L_cp+44.0)/2+2;
            color([0.34,0.44,0.60]) translate([hx, yc+sy*8.5-11.0/2, t_sub+0.45])
                cube([11.0,11.0,0.72]);
        }
    }
}

module skived_coldplate() {
    z0 = t_sub + 0.45 + t_die + t_tim;
    color([0.84,0.50,0.28]) {
        translate([-flange,-flange,z0]) chamfer_plate(L_cp+2*flange, W_cp+2*flange, t_base, 6);
        pitch = w_ch + w_fin; y0 = (W_cp - (N_ch*pitch+w_fin))/2; x0 = (L_cp-L_ch)/2;
        for (k=[0:N_ch]) translate([x0, y0+k*pitch, z0+t_base]) cube([L_ch, w_fin, h_fin]);
        translate([2,2,z0+t_base+h_fin]) chamfer_plate(L_cp-4, W_cp-4, t_lid, 4);
    }
    // 8x M4 spring-loaded flange bolts
    for (bx=[-flange/2, L_cp/2, L_cp+flange/2], by=[-flange/2, W_cp+flange/2])
        color([0.72,0.75,0.79]) translate([bx,by,z0+t_base]) { cylinder(h=5.2, r=3.4, $fn=16); translate([0,0,5.2]) cylinder(h=2.8, r=4.1, $fn=6); }
}

package_stack();
skived_coldplate();
