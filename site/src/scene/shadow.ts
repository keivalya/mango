// A soft contact shadow: the scene is drawn from below as a darkness map, blurred twice and laid
// on the ground under the robot. Redrawn only when something moves.

import {
  Group,
  Mesh,
  MeshBasicMaterial,
  MeshDepthMaterial,
  OrthographicCamera,
  PlaneGeometry,
  ShaderMaterial,
  WebGLRenderTarget,
  type Scene,
  type WebGLRenderer,
} from "three";
import { HorizontalBlurShader } from "three/examples/jsm/shaders/HorizontalBlurShader.js";
import { VerticalBlurShader } from "three/examples/jsm/shaders/VerticalBlurShader.js";

export class ContactShadow {
  readonly group = new Group();
  private readonly target: WebGLRenderTarget;
  private readonly blurTarget: WebGLRenderTarget;
  private readonly camera: OrthographicCamera;
  private readonly depth: MeshDepthMaterial;
  private readonly hBlur = new ShaderMaterial(HorizontalBlurShader);
  private readonly vBlur = new ShaderMaterial(VerticalBlurShader);
  private readonly blurPlane: Mesh;
  private readonly plane: Mesh;

  constructor(readonly size: number, height: number, resolution = 512, opacity = 0.62) {
    this.target = new WebGLRenderTarget(resolution, resolution);
    this.target.texture.generateMipmaps = false;
    this.blurTarget = new WebGLRenderTarget(resolution, resolution);
    this.blurTarget.texture.generateMipmaps = false;

    const geometry = new PlaneGeometry(size, size).rotateX(Math.PI / 2);
    this.plane = new Mesh(
      geometry,
      new MeshBasicMaterial({ map: this.target.texture, opacity, transparent: true, depthWrite: false, toneMapped: false }),
    );
    this.plane.renderOrder = 1;
    this.plane.scale.y = -1;
    this.group.add(this.plane);
    this.blurPlane = new Mesh(geometry);
    this.blurPlane.visible = false;
    this.group.add(this.blurPlane);

    this.camera = new OrthographicCamera(-size / 2, size / 2, size / 2, -size / 2, 0, height);
    this.camera.rotation.x = Math.PI / 2;
    this.group.add(this.camera);

    // Darkness falls off with height above the ground.
    this.depth = new MeshDepthMaterial();
    this.depth.onBeforeCompile = (shader) => {
      shader.fragmentShader = shader.fragmentShader.replace(
        "gl_FragColor = vec4( vec3( 1.0 - fragCoordZ ), opacity );",
        "gl_FragColor = vec4( vec3( 0.16, 0.12, 0.07 ), pow( 1.0 - fragCoordZ, 2.6 ) );",
      );
    };
    this.depth.depthTest = false;
    this.depth.depthWrite = false;
  }

  setOpacity(value: number) {
    (this.plane.material as MeshBasicMaterial).opacity = value;
  }

  render(renderer: WebGLRenderer, scene: Scene, blur = 2.4) {
    const background = scene.background;
    scene.background = null;
    const env = scene.environment;
    this.plane.visible = false;
    scene.overrideMaterial = this.depth;
    const clear = renderer.getClearAlpha();
    renderer.setClearAlpha(0);
    renderer.setRenderTarget(this.target);
    renderer.clear();
    renderer.render(scene, this.camera);
    scene.overrideMaterial = null;

    this.pass(renderer, blur);
    this.pass(renderer, blur * 0.45);

    renderer.setRenderTarget(null);
    renderer.setClearAlpha(clear);
    scene.background = background;
    scene.environment = env;
    this.plane.visible = true;
  }

  private pass(renderer: WebGLRenderer, amount: number) {
    this.blurPlane.visible = true;
    this.blurPlane.material = this.hBlur;
    this.hBlur.uniforms.tDiffuse.value = this.target.texture;
    this.hBlur.uniforms.h.value = amount / 256;
    renderer.setRenderTarget(this.blurTarget);
    renderer.render(this.blurPlane, this.camera);
    this.blurPlane.material = this.vBlur;
    this.vBlur.uniforms.tDiffuse.value = this.blurTarget.texture;
    this.vBlur.uniforms.v.value = amount / 256;
    renderer.setRenderTarget(this.target);
    renderer.render(this.blurPlane, this.camera);
    this.blurPlane.visible = false;
  }

  dispose() {
    this.target.dispose();
    this.blurTarget.dispose();
  }
}
