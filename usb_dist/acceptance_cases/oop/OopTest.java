public class OopTest {
    public static void main(String[] args) {
        Animal lion = new Lion();
        Animal fish = new Fish();
        assert lion.speak().equals("roar");
        assert fish.speak().equals("blub");
        Swimmer swimmer = (Swimmer) fish;
        assert swimmer.swim().equals("swim");
        assert java.lang.reflect.Modifier.isAbstract(Animal.class.getModifiers());
        assert Swimmer.class.isInterface();
        System.out.println("OOP OK");
    }
}
