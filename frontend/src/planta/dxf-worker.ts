// Worker do dxf-viewer: o parse e a preparação da cena saem da thread principal (plantas grandes).
import { DxfViewer } from "dxf-viewer";

DxfViewer.SetupWorker();
